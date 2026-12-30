"""Offline tests for the private, authorisation-free reply proposal contract."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import json
import tempfile
import time
import unittest

from phoneflow.assistant import agent_reply, model, reply_choice, reply_engine
from phoneflow import social_media_reply as media, social_private_once as social
from test_m52_orchestrator import decision, Provider


def proposal(kind="video", **fields):
    args={"kind":kind, "query":"室外构图", "criteria":"有过程演示和成片", **fields}
    return lambda r: decision(r,("conversation.media_plan",args))


class ReplyChoiceTests(unittest.TestCase):
    def draft(self,*replies,platform="douyin",**kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            provider=Provider(*replies)
            answer,refs,calls=agent_reply.draft(Path(tmp),task_id="same-turn",epoch=2,
                platform=platform,provider=provider,deadline=time.monotonic()+8,profile={},
                context=[dict(actor="customer",kind="text",text="视频里说的是什么意思")],
                inspect=None,active=lambda:True,**kwargs)
            self.assertIn("先联合阅读",provider.requests[0]["context"]["reply_choice"])
            return answer,refs,calls

    def test_mentioning_a_video_does_not_force_a_search(self):
        answer,_,calls=self.draft(lambda r:decision(r,("conversation.draft",
                                   dict(text="把地平线放在上面那条线上",grounded=False))))
        self.assertEqual(calls,1)
        self.assertIn("text",answer)
        self.assertNotIn("media_plan",answer)

    def test_each_proposal_is_draft_only(self):
        for platform in ("douyin","xhs"):
            for kind in ("video","sticker"):
                answer,refs,calls=self.draft(proposal(kind),platform=platform,automatic_policy="仅限文字")
                self.assertEqual((refs,calls),([],1))
                self.assertEqual(set(answer),{"number","media_plan"})
                plan=answer["media_plan"]
                self.assertEqual(set(plan),{"version","kind","query","criteria"})
                self.assertEqual((plan["kind"],plan["version"]),(kind,1))

    def test_model_cannot_supply_target_or_publish_permission(self):
        for extra in ({"recipient":"other"},{"auto_eligible":True},{"tap":"123"},{"account":"test"}):
            with self.assertRaises(model.ModelInvalid):
                self.draft(proposal(**extra))
        with self.assertRaises(model.ModelInvalid):
            self.draft(proposal(),platform="wechat")

    def test_bad_topic_no_tool_effect_and_text_fallback(self):
        for value in ("",None,[], "x"*65,"@other","＠name","WWW.example.com","https://example.com","a\nb"):
            self.assertEqual(reply_choice.search_plan("sticker",value,"笑脸")["status"],"blocked")
        self.assertEqual(reply_choice.search_plan("publish","词","示范")["status"],"blocked")
        answer,_,calls=self.draft(proposal(query="@other"),
            lambda r:decision(r,("conversation.draft",dict(text="想看哪种示范",grounded=False))))
        self.assertEqual((answer["text"],calls),("想看哪种示范",2))

    def test_guidance_does_not_apply_to_public_comments(self):
        for audience in ("private","public"):
            result=reply_engine.prepare({"private":audience=="private"},{},audience=audience)
            self.assertEqual(reply_choice.GUIDANCE in result["reply_rules"],audience=="private")


class SharedCardTests(unittest.TestCase):
    incoming=("customer","text","下一条","","",False)
    prior=("operator","video_attachment","视频","前一条","甲",False)
    card=("operator","video_attachment","视频","构图 示范","乙",False)

    def locate(self,visible,source=None):
        return media.video_reply_index(visible,source or (self.prior,self.incoming),"乙","构图示范")

    def test_back_to_back_shares_with_delayed_caption_or_clipped_history(self):
        raw=(*self.card[:3],"",*self.card[4:])
        self.assertEqual(self.locate((self.prior,self.incoming,raw,self.incoming)),2)
        self.assertEqual(self.locate((self.incoming,self.card,self.incoming)),1)
        self.assertIsNone(self.locate((self.incoming,raw,self.incoming)))

    def test_reject_other_author_other_title_changed_turn_and_old_card(self):
        for card in ((*self.card[:4],"甲",False),(*self.card[:3],"另一个","乙",False),
                     (*self.card[:-1],True),("customer",*self.card[1:])):
            self.assertIsNone(self.locate((self.prior,self.incoming,card)))
        self.assertIsNone(self.locate((self.prior,self.card)))
        self.assertIsNone(self.locate((self.incoming,self.card,self.prior)))
        self.assertIsNone(self.locate((self.incoming,self.card),(self.incoming,self.card,self.incoming)))

    def test_unknown_submission_reconciles_only_on_matching_card_and_keeps_followup(self):
        scope=("douyin","device","owner","contact")
        item=SimpleNamespace(scope=scope,platform=scope[0],name="name",account=scope[2],contact=scope[3])
        source=json.dumps([self.prior,self.incoming],ensure_ascii=False,separators=(',',':'))
        event=dict(outgoing_kind="video_attachment",title="构图示范",author="乙",work_ref="work",
                   request_id=social.source_request_id(scope,source))
        phone=Mock()
        with tempfile.TemporaryDirectory() as d,patch.object(social,"open_contact",return_value=SimpleNamespace(unread=1)), \
                patch.object(social.native,"contact_from_chat",return_value=(None,object())), \
                patch.object(social,"observed_rows") as read,patch.object(social,"go_inbox"):
            work=Path(d)
            media.remember_unread(work,scope,1,identity_verified=True)
            for title,request,status in [("","same","needs_review"),("别的","same","needs_review"),
                    ("构图示范","other","needs_review"),("构图示范","same","confirmed")]:
                evidence=event if request=="same" else dict(event,request_id="wrong")
                media.mark(work,scope,"unknown",source,json.dumps(evidence))
                card=(*self.card[:3],title,*self.card[4:])
                rows=[dict(zip(("actor","kind","text","title","author","truncated"),r))
                      for r in (self.prior,self.incoming,card,self.incoming)]
                read.return_value=(rows,None)
                result=social.reconcile(work,item,phone,object(),media.get_pending(work,scope))
                self.assertEqual(result,status)
                pending=media.get_pending(work,scope)
                self.assertEqual(pending["status"],"pending" if status=="confirmed" else "unknown")
                self.assertEqual(pending["unread"],1)
            phone.tap.assert_not_called()
