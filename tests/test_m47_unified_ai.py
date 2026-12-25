"""M47: source-of-truth, migration, semantic dispatch and isolation."""
import json,sqlite3,time,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from phoneflow.assistant import records,reply_context as ctx,reply_engine as engine,knowledge,model,wechat_reply

def cfg(id,name=None):
    return {"_binding":{"device_id":id,"stable":True,"revision":"original"},"device":{"reply_profile":name}}

class M47(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(TemporaryDirectory()))
        self.a=cfg("a","小满"); self.b=cfg("b","客服")
        records.preferences(self.work,"remember",{"name":"小满","persona":"自然闲聊","style":"简短","memory":"不外传的过去内容"})
        records.preferences(self.work,"remember",{"name":"客服","persona":"乙商家","style":"正式"})
    def doc(self,scope,key,value,public=False):
        d=knowledge.stage(self.work,scope,key,"合成测试",facts=[{"key":key,"value":value}],public_allowed=public)
        knowledge.change(self.work,scope,d["id"],"confirm")
        return d
    def bind(self,device,scope):
        b=ctx.resolve(self.work,device)
        return ctx.bind(self.work,device,profile_name=b["profile_name"],knowledge_scope=scope,expected_revision=b["revision"])
    def response(self,**fields):return {"items":[{"number":1,**fields}]}
    def decide(self,platform,b,answers,audience="private"):
        if platform=="wechat":
            request,_=engine.build_request({"messages":[{"speaker":"customer","text":"A款多少钱"}]},b["profile"])
        else:
            request={"phase":"draft","private":audience=="private","items":[{"number":1,"platform":platform,"work":{"title":"A款"}}]}
            if audience=="private":request["private_scope"]="social"
        request=engine.prepare(request,b["profile"],audience=audience)
        provider=Mock();provider.complete.side_effect=answers
        result,refs=engine.decide(self.work,request,provider,time.monotonic()+10,b["knowledge_scope"],lambda:True,lambda _:None,lambda:True,audience=audience)
        return request,provider,result,refs
    def test_same_phone_three_platforms_same_profile_and_knowledge(self):
        self.doc("一","A款单价","80",True);self.doc("二","A款单价","99")
        a=self.bind(self.a,"一");b=self.bind(self.b,"二")
        for platform in ("wechat","douyin","xhs"):
            request,provider,answer,refs=self.decide(platform,a,[self.response(fact="A款单价"),self.response(text="80 元",reply_kind="grounded")])
            self.assertEqual(request["settings"]["name"],"小满")
            self.assertNotIn("memory",request["settings"])
            self.assertEqual(provider.complete.call_count,2)
            self.assertEqual(provider.complete.call_args.args[0]["confirmed_facts"][0]["value"],"80")
            self.assertTrue(knowledge.references_valid(self.work,refs,audience="private",scope="一"))
            self.assertEqual(answer["text"],"80 元")
        self.assertEqual(ctx.resolve(self.work,self.b),b)
        self.assertNotEqual(ctx.token(a),ctx.token(b))
    def test_configuration_changes_do_not_cross_devices(self):
        a=ctx.resolve(self.work,self.a);b=ctx.resolve(self.work,self.b)
        updated=ctx.bind(self.work,self.a,profile_name="客服",knowledge_scope=None,expected_revision=a["revision"])
        self.assertFalse(ctx.token_valid(self.work,ctx.token(a)));self.assertTrue(ctx.token_valid(self.work,ctx.token(updated)))
        self.assertEqual(ctx.resolve(self.work,self.b),b)
        self.assertEqual(ctx.resolve(self.work,cfg("a","小满")),updated)
        with self.assertRaises(records.StaleRevision):ctx.bind(self.work,self.a,profile_name="小满",knowledge_scope=None,expected_revision=a["revision"])
        with self.assertRaises(ValueError):records.preferences(self.work,"delete-profile",{"name":"客服","revision":b["profile_revision"]})
    def test_incomplete_identity_and_ambiguous_unconfigured(self):
        with self.assertRaises(LookupError):ctx.resolve(self.work,cfg("",None))
        with self.assertRaises(LookupError):ctx.resolve(self.work,cfg("new",None))
        explicit=ctx.bind(self.work,cfg("new"),profile_name=None,knowledge_scope=None,expected_revision=0)
        self.assertEqual(explicit["profile"],{})
        records.preferences(self.work,"remember",{"name":"客服","use_by_default":True})
        self.assertEqual(ctx.resolve(self.work,cfg("new")),explicit)
    def test_public_rules_and_withdrawn_reference(self):
        public=self.doc("一","A款","80",True);self.doc("一","保密报价","9")
        a=self.bind(self.a,"一")
        req,provider,answer,refs=self.decide("douyin",a,[self.response(fact="保密报价"),self.response(text="无法确认",reply_kind="clarification")],"public")
        self.assertNotIn("confirmed_facts",provider.complete.call_args.args[0]);self.assertFalse(refs)
        req,provider,answer,refs=self.decide("xhs",a,[self.response(fact="A款"),self.response(text="公开价80",reply_kind="grounded")],"public")
        self.assertEqual(refs[0]["audience"],"public");self.assertTrue(knowledge.references_valid(self.work,refs,audience="public",scope="一"))
        knowledge.change(self.work,"一",public["id"],"withdraw")
        self.assertFalse(knowledge.references_valid(self.work,refs,audience="public",scope="一"))
    def test_public_conflict_hidden_value_and_title_never_exposed(self):
        self.doc("一","A款","80",True)
        other=knowledge.stage(self.work,"一","隐藏报价","内部来源",facts=[{"key":"A款","value":"99"}])
        knowledge.change(self.work,"一",other["id"],"confirm")
        a=self.bind(self.a,"一")
        _,provider,answer,refs=self.decide("xhs",a,[self.response(fact="A款"),self.response(text="请核对",reply_kind="clarification")],"public")
        supplied=json.dumps(provider.complete.call_args.args[0],ensure_ascii=False)
        self.assertNotIn("99",supplied);self.assertNotIn("内部来源",supplied);self.assertFalse(refs)
    def test_real_report_seed_uses_actual_device_persona_not_global(self):
        records.preferences(self.work,"remember",{"name":"客服","use_by_default":True})
        ctx.resolve_source(self.work,{"mode":"adb","device_identity":"a","source_reply_profile":"小满"})
        self.assertEqual(ctx.resolve(self.work,self.a)["profile_name"],"小满")
        ctx.resolve_source(self.work,{"mode":"adb","device_identity":"a","source_reply_profile":"客服"})
        self.assertEqual(ctx.resolve(self.work,self.a)["profile_name"],"小满")
        ctx.resolve_source(self.work,{"mode":"mock","device_identity":"b","source_reply_profile":"小满"})
        self.assertEqual(ctx.resolve(self.work,self.b)["profile_name"],"客服")
    def test_no_scope_one_call_and_unified_privacy(self):
        a=ctx.resolve(self.work,self.a)
        _,provider,answer,refs=self.decide("xhs",a,[self.response(text="笑死了！")])
        self.assertEqual(records.format_casual_reply(answer["text"]),"笑死了");self.assertEqual(provider.complete.call_count,1)
        _,provider,answer,refs=self.decide("douyin",a,[self.response(fact="A款")])
        self.assertIn("question",answer);self.assertFalse(refs)
    def test_links_and_literal_values(self):
        value="访问 https://example.com/a?q=1&x=2，联系 a+b@example.com，价格3.14元。"
        self.assertEqual(records.format_casual_reply(value),"访问 https://example.com/a?q=1&x=2 联系 a+b@example.com 价格3.14元")
    def test_schema5_migrates_without_destroying_profile(self):
        with records.database(self.work,write=True) as db:
            db.execute("DROP TABLE device_ai_bindings");db.execute("PRAGMA user_version=5")
        self.assertEqual(ctx.resolve(self.work,self.a)["profile_name"],"小满")
        with records.database(self.work) as db:self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],6)
        self.assertEqual(ctx.resolve(self.work,self.a)["revision"],1)
    def test_orphan_old_draft_token_does_not_revive(self):
        a=ctx.resolve(self.work,self.a)
        ctx.bind(self.work,self.a,profile_name="客服",knowledge_scope=None,expected_revision=a["revision"])
        records.preferences(self.work,"delete-profile",{"name":"小满","revision":a["profile_revision"]})
        records.preferences(self.work,"remember",{"name":"小满","persona":"新人设"})
        self.assertFalse(ctx.token_valid(self.work,ctx.token(a)))
    def test_privacy_permissions_remain_independent(self):
        from phoneflow.assistant import model
        social={"phase":"draft","private":True,"private_scope":"social","reply_contract":"unified","items":[{"number":1,"platform":"xhs","context":[]}]}
        wechat={"phase":"wechat","private":True,"private_scope":"wechat","items":[{"number":1,"messages":[]}]}
        only_wx=model.Settings("https://example.invalid/v1/chat/completions","test",provider="openai",allow_private=True,allow_social_private=False)
        only_social=model.Settings("https://example.invalid/v1/chat/completions","test",provider="openai",allow_private=False,allow_social_private=True)
        self.assertEqual(model.authorize_request(only_wx,wechat),"wechat")
        self.assertEqual(model.authorize_request(only_social,social),"social")
        with self.assertRaises(model.ModelUnavailable):model.authorize_request(only_wx,social)
        with self.assertRaises(model.ModelUnavailable):model.authorize_request(only_social,wechat)
        with self.assertRaises(model.ModelInvalid):engine.prepare(social,{},audience="public")
    def test_console_single_selected_device_changes(self):
        from phoneflow.console.service import Console
        from phoneflow.console import ai_settings
        from contextlib import nullcontext
        from unittest.mock import patch
        configs=[]
        for alias,serial in (("a","m47-a"),("b","m47-b")):
            path=self.work/(alias+".toml")
            path.write_text(f'[device]\\ndriver="adb"\\nalias="{alias}"\\nserial="{serial}"\\n'.replace("\\n","\n"),encoding="utf-8")
            configs.append(path)
        app=Console(self.work,configs)
        self.doc("业务","报价","80",True)
        self.assertEqual(ai_settings.view(app,{"device":"a"})["binding"]["state"],"unconfigured")
        self.assertEqual(ai_settings.view(app,{"device":"b"})["binding"]["state"],"unconfigured")
        with patch.object(app.access,"target",return_value=nullcontext((None,None))):
            result=ai_settings.change(app,{"op":"bind","device":"a","expected_revision":0,"profile_name":"小满","knowledge_scope":"业务"})
        self.assertEqual(result["binding"]["profile_name"],"小满")
        self.assertEqual(result["binding"]["knowledge_scope"],"业务")
        self.assertEqual(ai_settings.view(app,{"device":"b"})["binding"]["state"],"unconfigured")
    def test_old_enabled_plan_pauses_without_wiping_history(self):
        from phoneflow.assistant import scheduler
        sch=scheduler.Scheduler(self.work)
        with scheduler.database(self.work,True) as db:
            db.execute("INSERT INTO plans(id,spec,resource,enabled,epoch,state) VALUES(?,?,?,?,?,?)",("old",json.dumps({"kind":"wechat"}),"d",1,2,"active"))
            db.execute("INSERT INTO plans(id,spec,resource,enabled,epoch,state) VALUES(?,?,?,?,?,?)",("current",json.dumps({"kind":"wechat","reply_binding":{"revision":1}}),"d2",1,3,"active"))
        self.assertEqual(ctx.pause_legacy_plans(self.work),1)
        self.assertEqual(ctx.pause_legacy_plans(self.work),0)
        with scheduler.database(self.work) as db:
            self.assertEqual(tuple(db.execute("SELECT enabled,epoch,state FROM plans WHERE id='old'").fetchone()),(0,3,"paused"))
            self.assertEqual(db.execute("SELECT enabled FROM plans WHERE id='current'").fetchone()[0],1)
    def test_model_structured_response_cannot_select_scope(self):
        with self.assertRaises(model.ModelInvalid):model.validate(self.response(fact="A款",scope="别人"),"reply",{1})
        with self.assertRaises(model.ModelInvalid):model.validate(self.response(facts=["A"]*6),"reply",{1})
        self.assertEqual(model.validate(self.response(facts=["A","B"]),"reply",{1})[0]["facts"],["A","B"])

if __name__=="__main__":unittest.main()
