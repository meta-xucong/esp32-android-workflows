import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from console_device import fixture_phone,fixture_actions
from phoneflow.console import public_interaction as interaction
from phoneflow.console.catalog import RequestError
from phoneflow.runner import Action


class PublicInteractionTests(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app,self.registry=fixture_phone(self,self.work)
        self.addCleanup(self.wait)

    def wait(self):
        until=time.monotonic()+6
        while self.app.busy and time.monotonic()<until:
            time.sleep(.02)
        self.assertFalse(self.app.busy)

    def sample(self,platform):
        preset=platform+"_feedback"
        self.registry.return_value=fixture_actions(preset)
        rid=self.app.start({"preset":preset,"device":"test","params":{"keyword":("城市通勤" if platform=="xhs" else "城市骑行"),"posts":1,"threads":1}})["run_id"]
        self.wait()
        report=self.app.detail(rid)
        post=report["items"][0]
        body={"source_run":rid,"device":"test","platform":platform,"ref":post["ref"],"kind":"comment"}
        return body,post

    def test_creator_result_can_open_local_interaction_without_keyword(self):
        self.registry.return_value=fixture_actions("douyin_creator")
        rid=self.app.start({"preset":"douyin_creator","device":"test","params":{"creator":"演示骑手","account":"rider_demo","posts":1,"screens":1}})["run_id"]
        self.wait()
        reports=self.app.detail(rid)["items"]
        self.assertTrue(reports)
        post=reports[0];self.assertTrue(post["interaction_available"])
        data=interaction.get(self.app,{"device":"test","source_run":rid,"platform":"douyin","ref":post["ref"],"kind":"like"})
        self.assertEqual(data["revision"],"like")

    def test_prelaunch_failure_is_not_uncertain_submission(self):
        rid="fixture-prelaunch-failure"
        self.app.failures[rid]="设备任务未开始"
        status=interaction.status(self.app,{"device":"test","id":rid})
        self.assertEqual(status,{"status":"failed","send_state":"not_submitted","reason":"设备任务未开始"})

    def test_local_draft_confirmation_repeat(self):
        body,post=self.sample("xhs")
        start=interaction.get(self.app,body)
        self.assertIsNone(start["revision"])
        item=interaction.save(self.app,{**body,"revision":None,"text":"公开测试草稿"})
        self.assertEqual(item["text"],"公开测试草稿")
        self.assertFalse(self.app.busy)
        args={**body,"revision":item["revision"],"text":item["text"]}
        with self.assertRaises(RequestError):
            interaction.start(self.app,args)
        with self.assertRaises(RequestError):
            interaction.start(self.app,{**args,"confirm":True,"text":"另一条"})
        calls=[]
        self.registry.return_value={"xhs.comment":Action(lambda ctx,**kw:lambda:calls.append(kw),publish=True,device=True)}
        with patch("phoneflow.ownership.enroll",return_value="scope"),patch("phoneflow.ownership.Fence.available",return_value=True):
            rid=interaction.start(self.app,{**args,"confirm":True})["run_id"]
            self.wait()
            self.assertEqual(interaction.status(self.app,{"device":"test","id":rid})["send_state"],"submitted")
            self.assertEqual(calls[0]["target"]["ref"],post["ref"])
            with self.assertRaises(RequestError):
                interaction.start(self.app,{**args,"confirm":True})
            with self.assertRaises(RequestError):
                interaction.save(self.app,{**args,"text":"改稿也不能重置已提交状态"})
            after=interaction.get(self.app,body)
            self.assertEqual((after["state"],after["revision"],after["text"]),("submitted",item["revision"],item["text"]))
        self.assertEqual(len(calls),1)

    def test_exact_reply_isolated_across_platforms_and_authors(self):
        body,post=self.sample("xhs")
        row=next(c for c in post["comments"] if c.get("commenter_name"))
        item={**body,"kind":"reply","comment_id":row["id"]}
        result=interaction.get(self.app,item)
        self.assertEqual(result["target"]["comment"],row["text"])
        self.assertEqual(result["target"]["commenter"],row["commenter_name"])
        with self.assertRaises(RequestError):interaction.get(self.app,{**item,"comment_id":"wrong"})
        with self.assertRaises(RequestError):interaction.get(self.app,{**item,"platform":"douyin"})
        self.assertNotEqual(result["key"],interaction.get(self.app,body)["key"])

    def test_read_only_comment_draft_survives_but_submission_is_blocked(self):
        from phoneflow import archive
        body,post=self.sample("douyin")
        snap=archive.snapshot(self.work,body["source_run"])
        row=next(r for r in snap["data"]["rows"] if r["platform"]=="douyin" and r["post_ref"]==post["ref"])
        row["read_scope"]="visible_compose_threads"
        request={**body,"kind":"reply","comment_id":row["id"]}
        with patch("phoneflow.console.public_interaction.archive.snapshot",return_value=snap):
            state=interaction.get(self.app,request)
            self.assertFalse(state["submission_available"])
            saved=interaction.save(self.app,{**request,"revision":None,"text":"本地合成稿"})
            self.assertEqual(saved["text"],"本地合成稿")
            with patch.object(self.app,"_enqueue") as enqueue, self.assertRaises(RequestError):
                interaction.start(self.app,{**request,"confirm":True,"revision":saved["revision"],"text":saved["text"]})
            enqueue.assert_not_called()

    def test_like_requires_explicit_confirmation_and_is_once(self):
        body,post=self.sample("douyin");body["kind"]="like"
        entry=interaction.get(self.app,body)
        self.assertEqual(entry["revision"],"like")
        calls=[]
        self.registry.return_value={"douyin.like":Action(lambda ctx,**kw:lambda:calls.append(kw),device=True,publish=True)}
        with patch("phoneflow.ownership.enroll",return_value="scope"),patch("phoneflow.ownership.Fence.available",return_value=True):
            with self.assertRaises(RequestError):
                interaction.start(self.app,{**body,"revision":"like"})
            rid=interaction.start(self.app,{**body,"revision":"like","confirm":True})["run_id"]
            self.wait()
            self.assertEqual(interaction.status(self.app,{"device":"test","id":rid})["send_state"],"submitted")
            with self.assertRaises(RequestError):
                interaction.start(self.app,{**body,"revision":"like","confirm":True})
        self.assertEqual(len(calls),1)


    def test_forward_requires_specific_recipient_and_never_replays(self):
        body,post=self.sample("douyin"); body["kind"]="forward"
        with self.assertRaises(RequestError):
            interaction.get(self.app,body)
        body["recipient"]="测试联系人"
        entry=interaction.get(self.app,body)
        self.assertEqual(entry["target"]["recipient"],"测试联系人")
        self.assertNotEqual(entry["key"],interaction.get(self.app,{**body,"recipient":"另一联系人"})["key"])
        calls=[]
        self.registry.return_value={"douyin.forward":Action(lambda ctx,**kw:lambda:calls.append(kw),device=True,publish=True)}
        with patch("phoneflow.ownership.enroll",return_value="scope"),patch("phoneflow.ownership.Fence.available",return_value=True):
            with self.assertRaises(RequestError):
                interaction.start(self.app,{**body,"revision":"forward"})
            rid=interaction.start(self.app,{**body,"revision":"forward","confirm":True})["run_id"]
            self.wait()
            self.assertEqual(interaction.status(self.app,{"device":"test","id":rid})["send_state"],"submitted")
            with self.assertRaises(RequestError):
                interaction.start(self.app,{**body,"revision":"forward","confirm":True})
        self.assertEqual([(c["target"]["ref"],c["recipient"]) for c in calls],[(post["ref"],"测试联系人")])


    def test_xhs_forward_note_bound_to_one_work_and_recipient(self):
        body,post=self.sample("xhs")
        body.update(kind="forward",recipient="测试联系人",note="ESP32芯片测试")
        entry=interaction.get(self.app,body)
        self.assertEqual(entry["target"]["note"],body["note"])
        self.assertEqual(entry["key"],interaction.get(self.app,{**body,"note":"另一个备注"})["key"])
        calls=[]
        self.registry.return_value={"xhs.forward":Action(lambda ctx,**kw:lambda:calls.append(kw),device=True,publish=True)}
        with patch("phoneflow.ownership.enroll",return_value="scope"),patch("phoneflow.ownership.Fence.available",return_value=True):
            rid=interaction.start(self.app,{**body,"revision":"forward","confirm":True})["run_id"]
            self.wait()
            self.assertEqual(interaction.status(self.app,{"device":"test","id":rid})["send_state"],"submitted")
            with self.assertRaises(RequestError):interaction.start(self.app,{**body,"note":"另一个备注","revision":"forward","confirm":True})
        self.assertEqual([c["note"] for c in calls],[body["note"]])

    def test_single_ai_draft_on_each_platform_without_phone_or_submission(self):
        from phoneflow.console import one_shot
        from phoneflow.assistant import model
        from unittest.mock import Mock
        model.save_settings(self.work,{"endpoint":"local://harness","provider":"harness","model":"fixture"})
        for platform in ("xhs","douyin"):
            with self.subTest(platform=platform):
                body,post=self.sample(platform)
                row=next(r for r in post["comments"] if r.get("commenter_name"))
                body={**body,"kind":"reply","comment_id":row["id"],"revision":None,"confirmed":True}
                fake=Mock()
                fake.complete.return_value={"items":[{"number":1,"text":"测试草稿"}]}
                with patch.object(model,"create_provider",return_value=fake),patch.object(self.app,"_enqueue",side_effect=AssertionError("unexpected phone task")):
                    self.assertEqual(one_shot.generate(self.app,body)["text"],"测试草稿")
                    self.assertEqual(fake.complete.call_count,1)
                    request=fake.complete.call_args.args[0]
                    self.assertFalse(request["private"])
                    self.assertEqual(request["items"][0]["original_comment"]["text"],row["text"])
                    self.assertIn("discussion",request["items"][0])
                    with self.assertRaises(RequestError):one_shot.generate(self.app,{**body,"confirmed":False})
                    self.assertEqual(fake.complete.call_count,1)
                self.assertIsNone(interaction.get(self.app,body)["revision"])
    def test_late_public_generation_does_not_replace_manual_draft(self):
        from phoneflow.console import one_shot
        from phoneflow.assistant import model
        from unittest.mock import Mock
        body,_=self.sample("xhs");body.update(revision=None,confirmed=True)
        model.save_settings(self.work,{"endpoint":"local://harness","provider":"harness","model":"fixture"})
        def response(*args):
            interaction.save(self.app,{**body,"text":"operator edit"})
            return {"items":[{"number":1,"text":"late response"}]}
        with patch.object(model,"create_provider",return_value=Mock(complete=response)):
            with self.assertRaises(RequestError):one_shot.generate(self.app,body)
        self.assertEqual(interaction.get(self.app,body)["text"],"operator edit")

    def test_reference_change_disables_public_draft(self):
        from phoneflow.assistant import knowledge as k
        body,_=self.sample("xhs")
        doc=k.stage(self.work,"销售","报价","确认表",facts=[{"key":"A款","value":"100"}],public_allowed=True)
        k.change(self.work,"销售",doc["id"],"confirm")
        from phoneflow.assistant import reply_context
        from phoneflow.console.ai_settings import settings
        old=reply_context.for_alias(self.app,body["device"])
        reply_context.bind(self.work,settings(self.app,body["device"]),profile_name=old["profile_name"],knowledge_scope="销售",expected_revision=old["revision"])
        found=k.operation(self.work,"lookup",{"scope":"销售","question":"A款","audience":"public"})
        entry=interaction.save(self.app,{**body,"revision":None,"text":"A款100元","knowledge_refs":[found["reference"]]})
        self.assertFalse(entry["knowledge_stale"])
        k.change(self.work,"销售",doc["id"],"withdraw")
        self.assertTrue(interaction.get(self.app,body)["knowledge_stale"])
        with self.assertRaises(RequestError):
            interaction.start(self.app,{**body,"revision":entry["revision"],"text":entry["text"],"confirm":True})
