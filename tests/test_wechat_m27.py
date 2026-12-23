"""Offline M27 acceptance: synthetic text, media and model results only."""
import sys,time,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock,patch
from phoneflow.assistant import wechat_media as media,wechat_reply as reply,wechat_document as doc,model,knowledge
from phoneflow.console import one_shot,wechat_inbox as console
from phoneflow.console.catalog import RequestError
from phoneflow.adapters import wechat_inbox as store,wechat_context_visual as visual
from phoneflow.device.android import LayoutUnavailable
from phoneflow.device.commands import Control


def msg(text,speaker="customer"):
    return {"speaker":speaker,"text":text}


def asset(kind,**data):
    return {"speaker":"customer","type":kind,"text":None,**data}


class MultiMedia(unittest.TestCase):
    def test_media_choices_one_current_position_not_prior_or_unreadable(self):
        current={"messages":[asset("image"),msg("收到","operator"),asset("image"),asset("image"),
                             asset("file",filename="a.pdf"),asset("file",filename="b.docx"),msg("帮我看第二张")]}
        self.assertEqual([c["index"] for c in media.media_choices(current)],[2,3,4,5])
        self.assertIsNone(media.image_index(current))
        self.assertEqual(media.image_index(current,3),3)
        self.assertIsNone(media.image_index(current,0))
        self.assertIsNone(media.image_index(current,True))
        self.assertEqual(media.attachment_index(current,"file",5),5)
        self.assertIsNone(media.attachment_index(current,"voice",5))
        self.assertEqual(media.media_choices({**current,"current_view_start":5}),[{"index":5,"kind":"file","filename":"b.docx"}])

    def test_duplicate_filename_and_unconverted_nearby_voices_not_offered(self):
        current={"messages":[asset("file",filename="same.pdf"),asset("file",filename="same.pdf"),
                             asset("voice",duration_seconds=4),asset("voice",duration_seconds=5,transcript="清楚")]}
        self.assertEqual(media.media_choices(current),[{"index":3,"kind":"voice","duration_seconds":5}])

    def test_selected_second_image_uses_matching_region_only(self):
        current={"messages":[asset("image"),msg("第二张"),asset("image")]}
        boxes=[("customer",120,280,"image"),("customer",310,350,None),("customer",400,620,"image")]
        phone=Mock();phone.control=Control()
        encoder=Mock(return_value=b"\xff\xd8test")
        def read(*args,**kw):
            kw["latest_view"](400,800,b"pixels",current["messages"],0,boxes)
            return {"messages":current["messages"]}
        with patch.object(visual,"read",side_effect=read):
            i,_,_=media.capture(phone,None,None,"main","demo",{},current,selected=2,encoder=encoder)
            self.assertEqual(i,2)
            self.assertEqual(encoder.call_args.args[3],(56,400,308,621))
            with self.assertRaises(LayoutUnavailable):media.capture(phone,None,None,"main","demo",{},current,encoder=encoder)

    def test_console_rejects_wrong_index_and_never_saves_or_sends(self):
        from console_device import fixture_phone
        with TemporaryDirectory() as tmp:
            work=Path(tmp);app,_=fixture_phone(self,work)
            body={"device":"test","name":"fixture","confirmed":True}
            console.save(app,{"device":"test","names":["fixture"]})
            ident,account,name=console.selected(app,body)
            revision=store.store_context(work,ident,account,name,{"messages":[asset("image"),msg("选第二张"),asset("image")]})
            body.update(revision=revision,expected_draft=store.get_context(work,ident,account,name)["draft"])
            model.save_settings(work,{"endpoint":"local://harness","provider":"harness","model":"demo","allow_private":True})
            provider=Mock();provider.complete.return_value={"items":[{"number":1,"text":"草稿","reply_kind":"clarification"}]}
            with patch.object(model,"create_provider",return_value=provider),patch.object(console,"capture_thumbnail",return_value=(2,"data:image/jpeg;base64,ZmFrZQ==","viewer")) as capture:
                for bad in (True,1,99,-1,None):
                    with self.assertRaises(RequestError):one_shot.generate(app,{**body,"inspect_image":True,"media_index":bad},private=True)
                capture.assert_not_called();provider.complete.assert_not_called()
                result=one_shot.generate(app,{**body,"inspect_image":True,"media_index":2},private=True)
                self.assertEqual(result["text"],"草稿")
                self.assertEqual(provider.complete.call_args.args[0]["items"][0]["visual_preview_message_index"],2)
                self.assertEqual(store.get_context(work,ident,account,name)["draft"],body["expected_draft"])
                self.assertIsNone(console.submission(app,ident,account,name,revision))
                capture.return_value=(0,"data:image/jpeg;base64,ZmFrZQ==","viewer")
                provider.complete.reset_mock()
                with self.assertRaises(RequestError):one_shot.generate(app,{**body,"inspect_image":True,"media_index":2},private=True)
                provider.complete.assert_not_called()


class NativeExcerpt(unittest.TestCase):
    def test_word_text_unnumbered_only_visible_excerpt(self):
        phone=Mock();phone.control.remaining.return_value=80
        def locations(png,region,*args):
            return [] if args[-1]=="en-US" else [("示例正文：不能声称已读全文",(30,80))]
        codec=SimpleNamespace(locations=locations,pixels=Mock(return_value=(100,200,b"data")))
        with patch.dict(sys.modules,{"phoneflow.device.windows_ocr":codec}),patch.object(doc,"confirmed_view",return_value=b"preview"),patch.object(doc,"white_bands",return_value=[(45,140)]):
            result=doc.collect_preview(phone,allow_excerpt=True)
            self.assertEqual(result["coverage"],"partial_visible_excerpt")
            self.assertEqual(result["pages"],[])
            self.assertIsNone(result["total_pages"])
            self.assertIn("示例正文",result["excerpt"])
            phone.swipe.assert_not_called()
            with self.assertRaises(LayoutUnavailable):doc.collect_preview(phone,max_screens=1,allow_excerpt=False)


    def test_loading_preview_waits_without_scrolling_or_inventing_text(self):
        phone=Mock();phone.control.remaining.return_value=80
        def locations(png,region,*args):
            return [] if args[-1]=="en-US" else [("加载中" if png==b"loading" else "实际正文",(30,80))]
        codec=SimpleNamespace(locations=locations,pixels=Mock(return_value=(100,200,b"data")))
        with patch.dict(sys.modules,{"phoneflow.device.windows_ocr":codec}),patch.object(doc,"confirmed_view",side_effect=[b"loading",b"ready"]),patch.object(doc,"white_bands",return_value=[(45,140)]):
            result=doc.collect_preview(phone,allow_excerpt=True,max_screens=2)
        self.assertEqual(result["excerpt"],"实际正文");phone.swipe.assert_not_called();phone.pause.assert_called_once()


class CustomerQuality(unittest.TestCase):
    def test_truncated_current_turn_never_auto_and_model_sees_explicit_limits(self):
        rows=[msg(str(i)) for i in range(22)];rows[-1]=msg("x"*2100)
        ctx={"messages":rows,"current_turn_start":0}
        req,shown=reply.build_request(ctx,{})
        item=req["items"][0]
        self.assertTrue(item["history_gap"]);self.assertEqual(item["truncated_text_indices"],[19])
        self.assertEqual(len(shown[-1]["text"]),2000)
        self.assertFalse(reply.customer_text_ready(ctx))
        self.assertFalse(reply.customer_text_ready({"messages":[msg("a"*2001)]}))
        self.assertFalse(reply.customer_text_ready({"messages":[msg("怎么处理")],"history_gap":True}))
        self.assertTrue(reply.customer_text_ready({"messages":[msg("确认","operator"),msg("改12件"),msg("南京")]}))

    def test_missing_fact_cannot_be_relabelled_general_to_auto(self):
        request,_=reply.build_request({"messages":[msg("多少钱，什么时候发货？")]},{})
        with TemporaryDirectory() as tmp:
            provider=Mock();provider.complete.side_effect=[{"items":[{"number":1,"fact":"库存"}]},
                {"items":[{"number":1,"text":"可以发货","reply_kind":"general","auto_eligible":True}]}]
            answer,refs=reply.decide(Path(tmp),request,provider,time.monotonic()+10,"A",lambda:True,lambda _:None,lambda:True)
            self.assertIn("question",answer);self.assertEqual(refs,[])
            self.assertEqual(provider.complete.call_count,2)
            self.assertNotIn("confirmed_facts",provider.complete.call_args.args[0])

    def test_clarification_is_manual_when_fact_unknown(self):
        request,_=reply.build_request({"messages":[msg("报价") ]},{})
        with TemporaryDirectory() as tmp:
            provider=Mock();provider.complete.side_effect=[{"items":[{"number":1,"fact":"价格"}]},
                {"items":[{"number":1,"text":"请确认规格","reply_kind":"clarification","auto_eligible":True}]}]
            answer,refs=reply.decide(Path(tmp),request,provider,time.monotonic()+10,"A",lambda:True,lambda _:None,lambda:True)
            self.assertEqual(answer["text"],"请确认规格");self.assertFalse(answer["auto_eligible"]);self.assertEqual(refs,[])

    def test_fact_withdrawn_during_response_is_never_used(self):
        request,_=reply.build_request({"messages":[msg("报价") ]},{})
        with TemporaryDirectory() as tmp:
            work=Path(tmp);record=knowledge.stage(work,"A","虚构规格","虚构",facts=[{"key":"报价","value":"10"}])
            knowledge.change(work,"A",record["id"],"confirm")
            provider=Mock()
            def complete(req,deadline):
                if "confirmed_facts" not in req:return {"items":[{"number":1,"fact":"报价"}]}
                knowledge.change(work,"A",record["id"],"withdraw")
                return {"items":[{"number":1,"text":"10","reply_kind":"grounded","auto_eligible":True}]}
            provider.complete.side_effect=complete
            answer,refs=reply.decide(work,request,provider,time.monotonic()+10,"A",lambda:True,lambda _:None,lambda:True)
            self.assertIn("question",answer);self.assertEqual(refs,[])

    def test_multi_fact_lookup_two_calls_and_partial_no_auto(self):
        request,_=reply.build_request({"messages":[msg("A款多少钱？库存多少？")]},{})
        with TemporaryDirectory() as tmp:
            work=Path(tmp)
            data=knowledge.stage(work,"A","虚构","虚构",facts=[{"key":"A款价格","value":"10"}])
            knowledge.change(work,"A",data["id"],"confirm")
            provider=Mock()
            provider.complete.side_effect=[{"items":[{"number":1,"facts":["A款价格","A款库存"]}]},
                {"items":[{"number":1,"text":"价格10，库存待确认","reply_kind":"grounded","auto_eligible":True}]}]
            charges=[]
            answer,refs=reply.decide(work,request,provider,time.monotonic()+10,"A",lambda:True,charges.append,lambda:True)
            self.assertFalse(answer["auto_eligible"]);self.assertEqual(len(refs),1);self.assertEqual(charges,[1,0])
            self.assertEqual(answer["unconfirmed_facts"],["A款库存"])
            sent=provider.complete.call_args.args[0]
            self.assertEqual(sent["knowledge_status"],{"status":"partial","queries":[{"question":"A款价格","status":"confirmed"},{"question":"A款库存","status":"missing"}]})
            self.assertEqual([f["key"] for f in sent["confirmed_facts"]],["A款价格"])
            data2=knowledge.stage(work,"A","虚构库存","虚构",facts=[{"key":"A款库存","value":"20"}])
            knowledge.change(work,"A",data2["id"],"confirm")
            provider.complete.side_effect=[{"items":[{"number":1,"facts":["A款价格","A款库存"]}]},
                {"items":[{"number":1,"text":"价格10，库存20","reply_kind":"grounded","auto_eligible":True}]}]
            answer,refs=reply.decide(work,request,provider,time.monotonic()+10,"A",lambda:True,lambda _:None,lambda:True)
            self.assertTrue(answer["auto_eligible"]);self.assertEqual(len(refs),2)
            self.assertTrue(knowledge.references_valid(work,refs))

    def test_multi_fact_contract_and_budget(self):
        for bad in ([],["价格","价格"],["价格"]*6,[""],["x"*241],True):
            with self.assertRaises(model.ModelInvalid):
                model.validate({"items":[{"number":1,"facts":bad}]},"wechat",{1})
        with self.assertRaises(model.ModelInvalid):
            model.validate({"items":[{"number":1,"facts":["价格"]}]},"draft",{1})
        with self.assertRaises(model.ModelInvalid):
            model.validate({"items":[{"number":1,"fact":"x"*241}]},"wechat",{1})
        request,_=reply.build_request({"messages":[msg("咨询两项业务")]},{})
        with TemporaryDirectory() as tmp:
            provider=Mock();provider.complete.return_value={"items":[{"number":1,"facts":["价格","库存"]}]}
            answer,refs=reply.decide(Path(tmp),request,provider,time.monotonic()+10,"A",lambda:False,lambda _:None,lambda:True)
            self.assertIn("question",answer);self.assertEqual(refs,[]);provider.complete.assert_called_once()

    def test_partial_facts_never_spend_fixed_template_grant(self):
        from phoneflow.assistant import scheduler, wechat_watch
        with TemporaryDirectory() as tmp:
            work=Path(tmp);sch=scheduler.Scheduler(work)
            cfg=model.save_settings(work,{"endpoint":"http://127.0.0.1:9000/v1/chat/completions","model":"fake","allow_private":True})
            store.save_scope(work,"device","main",["模拟联系人"])
            spec={"kind":"wechat","task":None,"name":"模拟计划","mode":"adb","device":"lab","identity":"device",
                  "account":"main","names":["模拟联系人"],"config":"fake","knowledge_scope":"A",
                  "auto":{"targets":["模拟联系人"],"texts":["部分信息待确认"],"max_sends":1}}
            plan=sch.create_spec(spec,"device",{"interval_minutes":1,"max_calls":2,"max_items":1})
            sch.enable(plan["id"],True,authorized=True,configuration=cfg)
            def phone(work,spec,stop,seconds,target=None):
                if target:store.store_context(work,"device","main",target,{"messages":[msg("问价格库存")],"unclassified_lines":0})
                else:store.mark(work,"device","main",{"模拟联系人":(1,"unread")})
                return True
            provider=Mock();provider.complete.side_effect=[{"items":[{"number":1,"facts":["价格","库存"]}]},
                {"items":[{"number":1,"text":"部分信息待确认","reply_kind":"clarification","auto_eligible":True}]}]
            with patch.object(wechat_watch,"check_ready",return_value=True),patch.object(wechat_watch,"do_phone",side_effect=phone),patch.object(wechat_watch,"unchanged"),patch.object(wechat_watch,"send_approved") as submit:
                self.assertEqual(sch.tick(lambda _:provider)["outcome"],"partial")
                submit.assert_not_called()
            self.assertEqual(sch.get(plan["id"])["sent_attempts"],0)
            ctx=store.get_context(work,"device","main","模拟联系人")
            self.assertEqual(ctx["draft"],"部分信息待确认")
            self.assertIn("待核实事实",ctx["review_reason"])
