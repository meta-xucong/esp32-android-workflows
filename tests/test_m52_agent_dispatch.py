"""M52 agent send-path tests: real schedulers / ledgers, synthetic handsets only."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import patch

from phoneflow import social_private_once as social,social_media_reply as media
from phoneflow.assistant import scheduler,mobile_agent,model,knowledge,reply_context
from phoneflow.publishing import TargetUnavailable
import test_social_paged_pressure as paged
from test_social_scenario_stress import BIND
from test_m52_orchestrator import decision


class DispatchTests(TestCase):
    def fixture(self,root,st,platform,*,kind="text",eligible=True,inspect=True,max_sends=1,hook=None,knowledge_scope=False,initial_fact=False):
        app,phone,items=paged.PagedPressure.setup_case(self,root,st,platform,2)
        st.enter_context(patch("phoneflow.device.windows_ocr.recovery_jpeg",side_effect=lambda raw,*a,**kw:raw))
        target=phone.children[0];target.reset_round("dispatch-test",kind)
        target.locked=False;target.awake=True;target.control=phone.control
        phone.children[1].unread=0
        if knowledge_scope:
            doc=knowledge.stage(root,"shop","verified product","test",facts=[{"key":"price","value":"12","unit":"yuan"}])
            if initial_fact:knowledge.change(root,"shop",doc["id"],"confirm")
            from phoneflow import live
            settings=live.binding(root/"fake.toml","lab")[0]
            snapshot=reply_context.resolve(root,settings)
            reply_context.bind(root,settings,profile_name=snapshot["profile_name"],knowledge_scope="shop",expected_revision=snapshot["revision"])
        calls=[];original=phone.complete;read=False
        def complete(req,deadline):
            nonlocal read
            calls.append(req["phase"])
            if req["phase"]!="agent":return original(req,deadline)
            auto="automatic_reply_policy" in req["context"]
            if auto and kind!="text" and inspect and not read:
                read=True
                return decision(req,("media.inspect",{}))
            if hook is not None:
                proposed=hook(req,phone,items)
                if proposed is not None:return proposed
            return decision(req,("conversation.draft",{"text":"synthetic reply","grounded":False,**({"auto_eligible":eligible} if auto else {})}))
        st.enter_context(patch.object(phone,"complete",side_effect=complete))
        st.enter_context(patch.object(mobile_agent,"application",return_value=app))
        clock=[1780000000];sch=scheduler.Scheduler(root,lambda:clock[0])
        key=mobile_agent.target_key(platform,items[0].account,items[0].contact)
        p=sch.create_mobile_agent(root/"fake.toml","lab",[platform],{"interval_minutes":1,"seconds":300,"max_calls":10},
              auto={"targets":[key],"policy":"Only natural replies to synthetic test messages; no commitments.","max_sends":max_sends})
        sch.enable(p["id"],True,authorized=True,configuration=model.load_settings(root))
        return app,phone,items,calls,clock,sch,p,key

    def tick(self,sch,phone):
        return sch.tick(lambda _:phone)

    def test_media_proposal_does_not_spend_text_authorization_or_switch_contacts(self):
        for platform,kind in (("douyin","video"),("xhs","sticker")):
            with self.subTest(platform=platform),TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d)
                def choose(req,phone,items):
                    return decision(req,("conversation.media_plan",dict(
                        kind=kind,query="户外",criteria="真实场景")))
                _,phone,items,calls,clock,sch,p,key=self.fixture(root,st,platform,hook=choose)
                result=self.tick(sch,phone)
                pending=media.get_pending(root,items[0].scope)
                self.assertEqual(pending["status"],"needs_review",result)
                data=json.loads(pending["evidence"])
                self.assertEqual(data["media_plan"]["proposal"]["kind"],kind)
                self.assertNotIn("agent_preview",data)
                self.assertNotIn("prepared_text",data)
                phone.children[0].unread=1
                clock[0]+=60
                before=calls.count("agent")
                self.tick(sch,phone)
                self.assertEqual(calls.count("agent"),before)
                self.assertEqual(media.get_pending(root,items[0].scope)["status"],"needs_review")
                self.assertEqual([h.sent for h in phone.children],[[],[]])
                with scheduler.database(root) as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM send_grants").fetchone()[0],0)

    def test_text_and_media_send_once_exact_scope_two_platforms(self):
        for platform in ("douyin","xhs"):
            for kind in ("text","video"):
                with self.subTest(platform=platform,kind=kind),TemporaryDirectory() as d,ExitStack() as st:
                    root=Path(d);app,phone,items,calls,clock,sch,p,key=self.fixture(root,st,platform,kind=kind)
                    phone.children[1].unread=1
                    outcome=self.tick(sch,phone)
                    self.assertEqual(outcome["outcome"],"partial",outcome)
                    self.assertEqual(phone.children[0].sent,["synthetic reply ESP32"+chr(33455)+chr(29255)+chr(27979)+chr(35797)],outcome)
                    self.assertEqual(phone.children[1].sent,[])
                    self.assertEqual(sch.get(p["id"])["send_status"],{"submitted":1})
                    self.assertEqual(sch.get(p["id"])["last"]["used_calls"],len(calls))
                    self.assertEqual(sch.get(p["id"])["last"]["used_items"],2)
                    self.assertEqual(media.get_pending(root,items[0].scope)["status"],"confirmed")
                    self.assertEqual(media.get_pending(root,items[1].scope)["status"],"needs_review")
                    # Reappearance of a badge and then a genuinely new source
                    # must not spend a second outbound permission.
                    phone.children[0].unread=1;clock[0]+=60;self.tick(sch,phone)
                    self.assertEqual(phone.sends,1)
                    t=phone.children[0];t.reset_round("new-turn","text");t.locked=False;t.awake=True;t.control=phone.control
                    clock[0]+=60;self.tick(sch,phone)
                    self.assertEqual(phone.sends,1)
                    self.assertEqual(sch.get(p["id"])["sent_attempts"],1)

    def test_model_declines_or_skips_original_media_no_send(self):
        for kind,eligible,inspect in (("text",False,True),("video",True,False)):
            with self.subTest(kind=kind),TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);app,phone,items,calls,clock,sch,p,key=self.fixture(root,st,"xhs",kind=kind,eligible=eligible,inspect=inspect)
                outcome=self.tick(sch,phone)
                self.assertEqual(outcome["outcome"],"partial",outcome)
                self.assertEqual(phone.sends,0)
                self.assertEqual(sch.get(p["id"])["sent_attempts"],0)
                preview=json.loads(media.get_pending(root,items[0].scope)["evidence"])["agent_preview"]
                self.assertFalse(preview["auto_eligible"])

    def test_scope_revoked_during_model_no_send(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d)
            def revoke(req,phone,items):
                social.revoke(root,"douyin",BIND,items[0].account,items[0].contact)
            app,phone,items,calls,clock,sch,p,key=self.fixture(root,st,"douyin",hook=revoke)
            outcome=self.tick(sch,phone)
            self.assertEqual(outcome["outcome"],"scope_changed",outcome)
            self.assertEqual(phone.sends,0)
            self.assertFalse(sch.get(p["id"])["enabled"])

    def test_uncertain_submit_never_repeated_after_worker_restart(self):
        for platform in ("douyin","xhs"):
            with self.subTest(platform=platform),TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);app,phone,items,calls,clock,sch,p,key=self.fixture(root,st,platform)
                phone.children[0].fail_send=True
                self.tick(sch,phone)
                self.assertEqual(phone.sends,1)
                self.assertEqual(sch.get(p["id"])["send_status"],{"unknown":1})
                clock[0]+=60;phone.offset=0
                sch=scheduler.Scheduler(root,lambda:clock[0])
                self.tick(sch,phone)
                self.assertEqual(phone.sends,1)
                self.assertEqual(sch.get(p["id"])["sent_attempts"],1)
                self.assertEqual(sch.get(p["id"])["send_status"],{"submitted":1})

    def test_proven_pre_dispatch_failure_reuses_saved_preview_once(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);app,phone,items,calls,clock,sch,p,key=self.fixture(root,st,"douyin")
            with patch.object(media,"promote_agent_preview",side_effect=TargetUnavailable):
                self.tick(sch,phone)
            self.assertEqual(phone.sends,0)
            self.assertEqual(sch.get(p["id"])["send_status"],{"not_submitted":1})
            first=len(calls)
            clock[0]+=60;phone.offset=0
            outcome=self.tick(sch,phone)
            self.assertEqual(phone.sends,1,outcome)
            self.assertEqual(len(calls),first)
            self.assertEqual(sch.get(p["id"])["send_status"],{"submitted":1})
            self.assertEqual(sch.get(p["id"])["sent_attempts"],1)

    def test_interrupted_before_native_fence_proven_unsent_resume(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);app,phone,items,calls,clock,sch,p,key=self.fixture(root,st,"douyin")
            run=sch.claim()
            # The adapter writes the preview, but emulate process death after
            # reserving the scheduler grant and before taking the native fence.
            with patch.object(media,"promote_agent_preview",side_effect=TargetUnavailable),patch.object(sch,"record_send"):
                mobile_agent.drive(sch,run,phone,app=app)
            self.assertEqual(phone.sends,0)
            self.assertEqual(sch.get(p["id"])["send_status"],{"reserved":1})
            self.assertEqual(sch.recover_abandoned_worker(),1)
            self.assertEqual(sch.get(p["id"])["send_status"],{"unknown":1})
            before=len(calls);clock[0]+=60
            outcome=self.tick(sch,phone)
            self.assertEqual(phone.sends,1,outcome)
            self.assertEqual(len(calls),before)
            self.assertEqual(sch.get(p["id"])["send_status"],{"submitted":1})

    def test_proven_pre_click_composer_failure_resume_without_retyping(self):
        from phoneflow.device.commands import CommandTimeout
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);app,phone,items,calls,clock,sch,p,key=self.fixture(root,st,"douyin")
            original=media.prepare_reply
            def after_prepare(*args,**kw):
                original(*args,**kw)
                raise CommandTimeout()
            with patch.object(media,"prepare_reply",side_effect=after_prepare):
                self.tick(sch,phone)
            self.assertEqual(phone.sends,0)
            self.assertEqual(sch.get(p["id"])["send_status"],{"not_submitted":1})
            self.assertTrue(phone.children[0].draft)
            before=len(calls);clock[0]+=60
            with patch.object(phone,"write",side_effect=AssertionError("already prepared; do not type twice")):
                outcome=self.tick(sch,phone)
            self.assertEqual(phone.sends,1,outcome)
            self.assertEqual(len(calls),before)
            self.assertEqual(sch.get(p["id"])["send_status"],{"submitted":1})

    def test_new_message_during_model_invalidates_old_answer(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d)
            def new(req,phone,items):
                phone.active.rows.append({"actor":"customer","kind":"text","text":"new request"})
            app,phone,items,calls,clock,sch,p,key=self.fixture(root,st,"douyin",hook=new)
            self.tick(sch,phone)
            self.assertEqual(phone.sends,0)
            self.assertEqual(sch.get(p["id"])["sent_attempts"],0)

    def test_forged_or_stale_preview_does_not_reserve(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);app,phone,items,calls,clock,sch,p,key=self.fixture(root,st,"douyin")
            run=sch.claim()
            # Persist the model proposal without permitting the actual grant.
            with patch.object(sch,"reserve_send",return_value=None):
                mobile_agent.drive(sch,run,phone,app=app)
            pending=media.get_pending(root,items[0].scope)
            evidence=json.loads(pending["evidence"]);preview=evidence["agent_preview"]
            rev=social.source_request_id(items[0].scope,pending["source"])
            args=dict(reply_kind=preview["reply_kind"],refs=preview["refs"],auto_eligible=True)
            self.assertIsNone(sch.reserve_send(run,key,rev,"forged response",**args))
            self.assertIsNone(sch.reserve_send(run,key,"old source",preview["text"],**args))
            wrong=mobile_agent.target_key("douyin",items[1].account,items[1].contact)
            self.assertIsNone(sch.reserve_send(run,wrong,rev,preview["text"],**args))
            # Modifying the local preview's consent/model snapshot cannot
            # silently transform a prior valid draft into an automatic grant.
            evidence["agent_preview"]["policy"]["policy"]["model"]["model"]="other"
            media.mark(root,items[0].scope,"needs_review",pending["source"],json.dumps(evidence))
            self.assertIsNone(sch.reserve_send(run,key,rev,preview["text"],**args))
            self.assertEqual(sch.get(p["id"])["sent_attempts"],0)
            self.assertEqual(phone.sends,0)

    def test_unconfirmed_knowledge_never_eligible_even_if_model_claims_true(self):
        from phoneflow.assistant import agent_reply
        from test_m52_orchestrator import Provider
        import time
        with TemporaryDirectory() as d:
            root=Path(d)
            provider=Provider(lambda r:decision(r,("knowledge.lookup",{"question":"missing price"})),
                lambda r:decision(r,("conversation.draft",{"text":"must verify","grounded":False,"auto_eligible":True})))
            with patch.object(agent_reply.knowledge,"operation",return_value={"status":"missing","facts":[]}):
                answer,refs,calls=agent_reply.draft(root,task_id="test",epoch=1,platform="xhs",
                    context=[{"actor":"customer","kind":"text","text":"price"}],profile={},
                    inspect=None,provider=provider,active=lambda:True,deadline=time.monotonic()+20,scope="shop",automatic_policy="verified facts only")
            self.assertFalse(answer["auto_eligible"])
            self.assertEqual(refs,[]);self.assertEqual(calls,2)


    def test_grounded_social_reply_uses_canonical_reference_and_rechecks_missing_fact(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d)
            def decide(req,phone,items):
                if not req.get("last_result"):return decision(req,("knowledge.lookup",{"question":"price"}))
                if req["last_result"][0].get("status")=="ok":
                    return decision(req,("conversation.draft",{"text":"12 yuan","grounded":True,"auto_eligible":True}))
                return decision(req,("conversation.draft",{"text":"need to check","grounded":False,"auto_eligible":True}))
            app,phone,items,calls,clock,sch,p,key=self.fixture(root,st,"xhs",hook=decide,knowledge_scope=True)
            self.tick(sch,phone)
            self.assertEqual(phone.sends,0)
            preview=json.loads(media.get_pending(root,items[0].scope)["evidence"])["agent_preview"]
            self.assertEqual(preview["unconfirmed_facts"],["price"])
            doc=knowledge.list_documents(root,"shop")["documents"][0]
            knowledge.change(root,"shop",doc["id"],"confirm")
            clock[0]+=60
            result=self.tick(sch,phone)
            self.assertEqual(phone.sends,1,result)
            self.assertTrue(phone.children[0].sent[0].startswith("12 yuan"))
            self.assertEqual(sch.get(p["id"])["send_status"],{"submitted":1})
            self.assertEqual(sch.get(p["id"])["last"]["used_calls"],2)


    def test_explicit_target_and_policy_required_before_activation(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);app,phone,items=paged.PagedPressure.setup_case(self,root,st,"douyin",2)
            sch=scheduler.Scheduler(root,lambda:1780000000)
            for auto in ({"targets":["unknown"],"policy":"test","max_sends":1},
                         {"targets":[mobile_agent.target_key("douyin",items[0].account,items[0].contact)],"policy":"","max_sends":1}):
                with self.assertRaises(ValueError):
                    sch.create_mobile_agent(root/"fake.toml","lab",["douyin"],{},auto=auto)
            self.assertEqual(sch.list(),[])
