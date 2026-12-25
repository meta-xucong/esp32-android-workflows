"""Offline fixtures exercise real archived comment storage/draft paths, never phone actions."""
import copy
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from console_device import fixture_actions, fixture_phone
from phoneflow import social_notification_link as link
from phoneflow.assistant import model
from phoneflow.console import public_interaction as pub, social_comments as comments
from phoneflow.console.catalog import RequestError


class NotificationLinkTests(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app,self.registry=fixture_phone(self,self.work)
        self.addCleanup(self.wait)

    def wait(self):
        until=time.monotonic()+6
        while self.app.busy and time.monotonic()<until:time.sleep(.02)
        self.assertFalse(self.app.busy)

    def sample(self,platform):
        preset=platform+"_feedback"
        self.registry.return_value=fixture_actions(preset)
        rid=self.app.start({"preset":preset,"device":"test","params":{
            "keyword":"城市通勤" if platform=="xhs" else "城市骑行","posts":1,"threads":2}})["run_id"]
        self.wait()
        post=self.app.detail(rid)["items"][0]
        rows=comments.report_for(self.app,{"source_run":rid,"device":"test","platform":platform},platform)[4]["rows"]
        row=next(c for c in rows if c.get("post_ref")==post["ref"] and c.get("commenter_name") and c.get("depth")==0)
        body={"source_run":rid,"platform":platform,"device":"test","account_ref":"test-own",
              "notice_kind":"comment","original_confirmed":True,"same_account_confirmed":True,
              "title":post["title"],"author_name":post["author_name"],"text":row["text"],
              "commenter_name":row["commenter_name"],"depth":row["depth"]}
        original={"source_run":rid,"platform":platform,"device":"test","kind":"reply",
                  "ref":post["ref"],"comment_id":row["id"]}
        return body,original,post

    def test_unique_exact_history_link_and_draft_both_platforms(self):
        model.save_settings(self.work,{"endpoint":"local://harness","provider":"harness","model":"fixture"})
        for platform in ("douyin","xhs"):
            with self.subTest(platform=platform):
                body,original,post=self.sample(platform)
                provider=Mock()
                provider.complete.return_value={"items":[{"number":1,"text":"测试草稿"}]}
                with patch.object(self.app,"_enqueue",side_effect=AssertionError("no phone task")),patch.object(model,"create_provider",return_value=provider):
                    result=link.associate(self.app,body)
                    self.assertEqual(result["status"],"linked_saved_original")
                    self.assertEqual(result["source"],original)
                    self.assertFalse(result["publication_authorized"])
                    # Without explicit source, look up bounded recent history on same device/platform.
                    without_source={k:v for k,v in body.items() if k!="source_run"}
                    self.assertEqual(link.associate(self.app,without_source)["source"],original)
                    draft=link.draft(self.app,{**body,"confirmed":True})
                    self.assertTrue(draft["draft_generated"]);self.assertFalse(draft["saved"])
                    self.assertEqual(draft["text"],"测试草稿")
                    req=provider.complete.call_args.args[0]
                    self.assertFalse(req["private"])
                    self.assertEqual(req["items"][0]["original_comment"]["text"],body["text"])
                    self.assertIsNone(pub.get(self.app,original)["revision"])
                    # No parallel store; use the existing draft and idempotency keys.
                    saved=pub.save(self.app,{**original,"revision":None,"text":"人工改好的草稿"})
                    again=link.draft(self.app,{**body,"confirmed":True})
                    self.assertEqual(again["text"],saved["text"])
                    self.assertFalse(again["draft_generated"])
                    self.assertEqual(provider.complete.call_count,1)
                    self.assertEqual(link.associate(self.app,body)["comment"]["key"],saved["key"])

    def test_preview_or_unconfirmed_original_never_matches(self):
        body,_,_=self.sample("xhs")
        variants=(
            {**body,"notice_kind":"mention"},
            {**body,"notice_kind":"like"},
            {**body,"original_confirmed":False},
            {**body,"same_account_confirmed":False},
            {**body,"account_ref":""},
            {**body,"depth":True},
            {**body,"depth":1},
            {**body,"text":""},
            {"platform":"xhs","device":"test","visible_preview":["评论通知"]},
        )
        with patch.object(pub,"source",side_effect=AssertionError("not authorized to resolve")):
            for edit in variants:
                with self.subTest(edit=edit),self.assertRaises(RequestError):link.associate(self.app,edit)

    def test_missing_and_wrong_platform_or_device_do_not_convert_to_generic_comment(self):
        body,_,_=self.sample("douyin")
        for edit in ({"text":"不存在的评论"},{"commenter_name":"另一位"},{"title":"另一个作品"},{"author_name":"另一个作者"},
                     {"platform":"xhs"},{"device":"wrong"},{"source_run":"not-found"},
                     {"device_id":"other-binding"},{"binding_revision":"old-binding"}):
            with self.subTest(edit=edit):
                result=link.associate(self.app,{**body,**edit})
                self.assertEqual(result["status"],"needs_review")
                self.assertNotIn("source",result)
                self.assertFalse(result["publication_authorized"])

    def test_multiple_originals_and_conflicting_same_id_require_review(self):
        body,original,_=self.sample("xhs")
        report=comments.report_for(self.app,body,"xhs")
        data=copy.deepcopy(report[4]);row=next(r for r in data["rows"] if r.get("id")==original["comment_id"])
        extra={**row,"id":"another-id","thread_ref":"another-id"}
        data["rows"].append(extra)
        with patch.object(comments,"report_for",return_value=(*report[:4],data)):
            result=link.associate(self.app,body)
            self.assertEqual((result["status"],result["candidate_count"]),("needs_review",2))
            self.assertEqual(link.associate(self.app,{**body,"comment_id":original["comment_id"]})["source"],original)
        # Same stored ID observed with conflicting content is not a candidate.
        data["rows"].pop();data["rows"].append({**row,"text":"冲突原文"})
        with patch.object(comments,"report_for",return_value=(*report[:4],data)):
            result=link.associate(self.app,body)
            self.assertEqual(result["status"],"needs_review")
            self.assertEqual(result["unavailable_records"],1)

    def test_nested_reply_only_with_exact_relation(self):
        body,original,post=self.sample("xhs")
        report=comments.report_for(self.app,body,"xhs")
        data=copy.deepcopy(report[4]);root=next(r for r in data["rows"] if r.get("id")==original["comment_id"])
        nested={**root,"id":"nested-fixture","depth":1,"thread_ref":root["id"],
                "parent_id":root["id"],"reply_to":root["commenter_name"],"text":"楼中楼测试"}
        data["rows"].append(nested)
        exact={**body,"depth":1,"text":nested["text"],"thread_ref":nested["thread_ref"],
               "parent_id":nested["parent_id"],"reply_to":nested["reply_to"]}
        with patch.object(comments,"report_for",return_value=(*report[:4],data)):
            found=link.associate(self.app,exact)
            self.assertEqual(found["source"]["comment_id"],nested["id"])
            self.assertEqual(link.associate(self.app,{**exact,"parent_id":"other"})["status"],"needs_review")
            manual={**body,"depth":1,"text":nested["text"],"parent_commenter_name":root["commenter_name"],"parent_text":root["text"]}
            self.assertEqual(link.associate(self.app,manual)["source"]["comment_id"],nested["id"])
            self.assertEqual(link.associate(self.app,{**manual,"parent_text":"另一条父评论"})["status"],"needs_review")

    def test_hold_and_unknown_are_never_regenerated(self):
        body,original,_=self.sample("douyin")
        held=comments.disposition(self.app,{**original,"disposition":"human","expected_status":"pending","revision":None},"douyin")
        self.assertEqual(held["status"],"human")
        with patch.object(link.one_shot,"generate",side_effect=AssertionError("must not draft held item")):
            outcome=link.draft(self.app,{**body,"confirmed":True})
            self.assertFalse(outcome["can_draft"]);self.assertFalse(outcome["draft_generated"])
        comments.disposition(self.app,{**original,"disposition":"pending","expected_status":"human","revision":None},"douyin")
        pub.save(self.app,{**original,"revision":None,"text":"旧草稿"})
        for state in ("unknown","submitted"):
            with patch.object(pub,"state",return_value=state),patch.object(link.one_shot,"generate",side_effect=AssertionError("result unknown")):
                outcome=link.draft(self.app,{**body,"confirmed":True})
                self.assertFalse(outcome["can_draft"]);self.assertFalse(outcome["draft_generated"])

    def test_changed_disposition_during_model_wait_discards_draft(self):
        body,original,_=self.sample("douyin")
        def response(*args,**kw):
            comments.disposition(self.app,{**original,"disposition":"ignored","expected_status":"pending","revision":None},"douyin")
            return {"text":"迟来的草稿","reason":None}
        with patch.object(link.one_shot,"generate",side_effect=response):
            with self.assertRaises(RequestError):link.draft(self.app,{**body,"confirmed":True})
        self.assertIsNone(pub.get(self.app,original)["revision"])


if __name__=="__main__":unittest.main()
