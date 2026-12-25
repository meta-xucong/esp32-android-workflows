"""Explicit commercial-API private scopes; only synthetic loopback traffic."""
import json
import tempfile
import time
import unittest
from dataclasses import asdict,replace
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch,Mock

from phoneflow.assistant import model,harness,wechat_reply,knowledge


def request(phase="draft",scope="social",private=True):
    body={"phase":phase,"private":private,"items":[{"number":1,"platform":"douyin","text":"Synthetic fixture only"}]}
    if scope is not None:body["private_scope"]=scope
    if phase=="social_media":body["images"]=["data:image/jpeg;base64,ZmFrZQ=="]
    if phase=="screen_recovery":
        body["items"]=[{"number":1,"app":"xhs"}]
        body["image"]="data:image/jpeg;base64,ZmFrZQ=="
    return body


class CommercialPrivateTests(unittest.TestCase):
    def setUp(self):
        seen=[];self.seen=seen
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                content=json.dumps({"items":[{"number":1,"text":"fixture draft"}]})
                encoded=json.dumps({"choices":[{"message":{"content":content}}]}).encode()
                self.send_response(200);self.send_header("Content-Length",str(len(encoded)));self.end_headers();self.wfile.write(encoded)
        self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=Thread(target=self.server.serve_forever,daemon=True);thread.start()
        self.addCleanup(self.server.server_close);self.addCleanup(thread.join,3);self.addCleanup(self.server.shutdown)
        self.base={"endpoint":f"http://127.0.0.1:{self.server.server_port}/v1","model":"fixture"}
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.work=Path(tmp.name)
    def test_legacy_wechat_permission_does_not_send_social(self):
        cfg=model.settings({**self.base,"allow_private":True})
        adapter=model.OpenAIModel(cfg,key="")
        for r in (request(),request(scope=None),request("social_media",scope=None),request("screen_recovery",scope=None),
                  {"phase":"draft","private":True,"social_attachment_preview":True,"items":[{"number":1}]}):
            with self.subTest(r=r),self.assertRaises(model.ModelUnavailable):adapter.complete(r,time.monotonic()+3)
        self.assertEqual(self.seen,[])
        # Existing explicitly authorized WeChat text remains usable.
        wechat={"phase":"wechat","private":True,"private_scope":"wechat","items":[{"number":1,"text":"fixture"}]}
        self.assertEqual(adapter.complete(wechat,time.monotonic()+3)["items"][0]["text"],"fixture draft")
        self.assertEqual(len(self.seen),1)

    def test_social_permission_is_independent_and_explicit(self):
        cfg=model.settings({**self.base,"allow_social_private":True})
        adapter=model.OpenAIModel(cfg,key="")
        self.assertEqual(model.authorize_request(cfg,request()),"social")
        self.assertEqual(adapter.complete(request(),time.monotonic()+3)["items"][0]["text"],"fixture draft")
        # Unlike a public draft, selected social/private media must not silently
        # become a public payload by deleting or falsifying the private flag.
        for r in (request(private=False),request("social_media",scope=None,private=False),
                  request("screen_recovery",scope=None,private=False), request(scope="wechat"),
                  {"phase":"draft","private":False,"items":[{"number":1,"platform":"xhs","context":[{"speaker":"customer","text":"fixture"}]}]}):
            with self.subTest(r=r),self.assertRaises(model.ModelInvalid):adapter.complete(r,time.monotonic()+3)
        with self.assertRaises(model.ModelUnavailable):
            adapter.complete({"phase":"wechat","private":True,"items":[{"number":1}]},time.monotonic()+3)
        self.assertEqual(len(self.seen),1)
        # Public posts still work without a private grant.
        public={"phase":"draft","private":False,"items":[{"number":1,"platform":"xhs","text":"Public fixture"}]}
        self.assertEqual(adapter.complete(public,time.monotonic()+3)["items"][0]["text"],"fixture draft")
        self.assertEqual(len(self.seen),2)

    def test_legacy_saved_file_and_harness_never_silently_enable_external(self):
        p=model.config_path(self.work);p.parent.mkdir(parents=True)
        p.write_text(json.dumps({**self.base,"allow_private":True}),encoding="utf8")
        self.assertFalse(model.load_settings(self.work).allow_social_private)
        self.assertFalse(model.status(self.work)["allow_social_private"])
        with self.assertRaises(model.ModelUnavailable):model.require_social_private(model.load_settings(self.work))
        local=model.settings({"provider":"harness","endpoint":"local://harness","model":"fixture","allow_private":True})
        self.assertEqual(model.authorize_request(local,request()),"social")
        local_denied=replace(local,allow_private=False)
        with self.assertRaises(model.ModelUnavailable):
            harness.HarnessModel(self.work,local_denied).complete(request(),time.monotonic()+1)
        self.assertEqual(harness.pending(self.work),[])
        with self.assertRaises(ValueError):model.settings({**self.base,"allow_social_private":"yes"})

    def test_destination_or_key_change_revokes_previously_selected_permission(self):
        config={**self.base,"allow_private":True,"allow_social_private":True}
        with patch.object(model,"dpapi",side_effect=lambda data,*a,**kw:data[::-1]):
            a=model.save_settings(self.work,config,api_key="fixture-one")
            self.assertTrue(a.allow_social_private and a.allow_private)
            b=model.save_settings(self.work,{**config,"model":"new"})
            self.assertFalse(b.allow_social_private or b.allow_private)
            c=model.save_settings(self.work,{**config,"model":"new"})
            self.assertTrue(c.allow_social_private and c.allow_private)
            d=model.save_settings(self.work,{**config,"model":"new"},api_key="fixture-two")
            self.assertFalse(d.allow_social_private or d.allow_private)
            self.assertNotEqual(c.credential_revision,d.credential_revision)
            e=model.save_settings(self.work,{**config,"model":"new"})
            self.assertTrue(e.allow_social_private)
            changed=model.save_settings(self.work,{**config,"endpoint":"https://synthetic.invalid/v1"})
            self.assertFalse(changed.allow_social_private or changed.allow_private)
        self.assertEqual(self.seen,[])

    def test_cached_provider_cannot_use_revoked_or_changed_settings(self):
        cfg=model.save_settings(self.work,{**self.base,"allow_social_private":True})
        adapter=model.create_provider(self.work,cfg)
        self.assertEqual(adapter.complete(request(),time.monotonic()+3)["items"][0]["text"],"fixture draft")
        model.save_settings(self.work,{**self.base,"allow_social_private":False})
        with self.assertRaises(model.ModelCancelled):adapter.complete(request(),time.monotonic()+3)
        self.assertEqual(len(self.seen),1)
        cfg=model.save_settings(self.work,{**self.base,"allow_social_private":True})
        stopped=model.create_provider(self.work,cfg,active=lambda:False)
        with self.assertRaises(model.ModelCancelled):stopped.complete(request(),time.monotonic()+3)
        self.assertEqual(len(self.seen),1)

    def test_malformed_commercial_values_raise_structured_model_error(self):
        bad=(("discover",{"number":1,"choice":[],"reason":"fixture"}),
             ("discover",{"number":1,"choice":"candidate","reason":"fixture","basis":{}}),
             ("social_media",{"number":1,"match":False,"kind":[],"visible_title":"","visible_author":"","observation":""}))
        for phase,item in bad:
            with self.subTest(phase=phase,item=item),self.assertRaises(model.ModelInvalid):
                model.validate({"items":[item]},phase,{1})

    def test_public_synthetic_probe_never_inherits_social_consent(self):
        cfg=model.settings({**self.base,"allow_social_private":True,"allow_private":True})
        self.assertTrue(model.probe(cfg)["ok"])
        body=json.loads(self.seen[0]["messages"][1]["content"])
        self.assertFalse(body["private"])
        self.assertIn("虚构",body["goal"])
        self.assertEqual(len(self.seen),1)


class WechatCancellationTests(unittest.TestCase):
    def test_expired_or_cancelled_decision_never_calls_provider_or_charges(self):
        with tempfile.TemporaryDirectory() as d:
            work=Path(d);req,_=wechat_reply.build_request({"messages":[{"speaker":"customer","text":"fixture"}]}, {})
            self.assertEqual(req["private_scope"],"wechat")
            provider=Mock();charge=Mock()
            for deadline,active,expected in ((time.monotonic()+5,lambda:False,model.ModelCancelled),
                                              (time.monotonic()-1,lambda:True,model.ModelTimeout)):
                with self.assertRaises(expected):
                    wechat_reply.decide(work,req,provider,deadline,None,lambda:False,charge,active)
            provider.complete.assert_not_called();charge.assert_not_called()

    def test_permission_change_during_charge_stops_before_second_model_call(self):
        with tempfile.TemporaryDirectory() as d:
            work=Path(d)
            req,_=wechat_reply.build_request({"messages":[{"speaker":"customer","text":"fixture"}]}, {})
            doc=knowledge.stage(work,"fixture","fixture","fixture",facts=[{"key":"价格","value":"10"}])
            knowledge.change(work,"fixture",doc["id"],"confirm")
            provider=Mock();provider.complete.return_value={"items":[{"number":1,"fact":"价格"}]}
            charges=[];active=[True]
            def charge(n):
                charges.append(n)
                if n==0:active[0]=False
            with self.assertRaises(model.ModelCancelled):
                wechat_reply.decide(work,req,provider,time.monotonic()+10,"fixture",lambda:True,charge,lambda:active[0])
            self.assertEqual(charges,[1,0]);provider.complete.assert_called_once()



if __name__=="__main__":unittest.main()
