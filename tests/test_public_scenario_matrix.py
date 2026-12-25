"""Repeated, offline public-action dispatch and target-change fault injection."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from uuid import uuid4
from phoneflow import runtime,entry,archive,workflows
from phoneflow.adapters.composer import Composer
from phoneflow.adapters.forward import Forward
from phoneflow.adapters.douyin_interactions import Interactions
from phoneflow.adapters.xhs_interactions import Likes
from phoneflow.device.commands import Control,CommandTimeout
from phoneflow.publishing import Permit
from test_forward import panel,picker,confirm,P,X
from test_composer import editor
from test_douyin_interactions import detail,TARGET
from test_xhs_interactions import view

class PublicScenarioMatrix(unittest.TestCase):
    def test_public_workflow_commit_boundary(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            # All phones here are strict local mocks. Exercise Unicode helper
            # payloads without relying on a generated, ignored workstation jar.
            # Real missing-helper/no-traffic contracts are tested separately.
            helper=root/"fixture-input.jar";helper.write_bytes(b"synthetic input helper")
            self.enterContext(patch("phoneflow.device.text_input.HELPER",helper))
            outcomes={"valid":0,"changed":0,"timeout":0,"duplicates":0,"unapproved":0}
            for platform,pkg in (("douyin",P),("xhs",X)):
                for op in ("like","comment","reply","forward"):
                    for scenario in ("valid","changed","timeout","unapproved"):
                        for repeat in range(3):
                            with self.subTest(platform=platform,op=op,scenario=scenario,repeat=repeat):
                                phone=Mock(control=Control());app=Mock(phone=phone)
                                target={**TARGET,"platform":platform}
                                args={"target":target}
                                if op=="like":
                                    if platform=="douyin":
                                        adapter=Interactions(app,pkg)
                                        phone.layout.side_effect=[detail(),detail(title="另一个作品") if scenario=="changed" else detail()]
                                        mutator=(890,460)
                                    else:
                                        adapter=Likes(app)
                                        app.verified_detail.side_effect=[(view("未点赞，点赞 10"),None),
                                            (view("取消点赞"),None) if scenario=="changed" else (view("未点赞，点赞 10"),None)]
                                        mutator=(555,1925)
                                    action=adapter.registry()[platform+".like"]
                                elif op=="forward":
                                    args["recipient"]="指定测试"
                                    adapter=Forward(app,platform,pkg)
                                    first=picker(pkg,["指定测试","别人"])
                                    # Successful UI may re-order candidates before commit.
                                    final=picker(pkg,["别人","指定测试"]) if scenario!="changed" else picker(pkg,["别人","另一人"])
                                    phone.layout.side_effect=[first,final]+([confirm("指定测试")] if platform=="xhs" else [])
                                    mutator=(885,755) if platform=="douyin" else (675,1125)
                                    action=adapter.registry()[platform+".forward"]
                                else:
                                    adapter=Composer(app,platform,pkg,None)
                                    text="模拟测试内容"
                                    args["text"]=text;hint="说点什么"
                                    if op=="reply":
                                        args["comment_ref"]={"id":"synthetic","text":"原文","post_ref":"sample"}
                                        hint="回复 @原作者："
                                    app.comment_entry.return_value=((100,200),"原作者")
                                    initial=editor(hint,pkg);initial.find(".//node[@text='发送']").set("enabled","false")
                                    phone.layout.side_effect=[initial,editor(text,pkg),editor("人工改稿" if scenario=="changed" else text,pkg)]
                                    mutator=(850,1100)
                                    action=adapter.registry()[platform+"."+op]
                                def tapped(*pt):
                                    if tuple(pt)==mutator and scenario=="timeout":raise CommandTimeout
                                phone.tap.side_effect=tapped
                                key=platform+"."+op
                                flow={"version":1,"name":"public-matrix","steps":[{"id":"submit","action":key,
                                    "args":{k:"$permit."+k for k in args}}]}
                                grant=Permit(str(uuid4()),key,args)
                                with patch("phoneflow.share_probe.open_panel",return_value=panel(pkg)):
                                    result=runtime.execute(root,snapshot={"flow":flow},mode="test",
                                        build_actions=lambda _:{key:action},permit=None if scenario=="unapproved" else grant)
                                    sent=sum(call.args==mutator for call in phone.tap.call_args_list)
                                    if scenario=="valid":
                                        self.assertEqual(result.get("submitted"),1);self.assertEqual(sent,1)
                                    elif scenario=="timeout":
                                        self.assertEqual(result.get("unknown"),1);self.assertEqual(sent,1)
                                    elif scenario=="changed":
                                        self.assertEqual(result.get("unknown"),1);self.assertEqual(sent,0)
                                        self.assertEqual(phone.tap.call_count,0 if op=="like" else 1)
                                    else:
                                        self.assertEqual(result.get("errors"),{"not_authorized":1});self.assertEqual(phone.tap.call_count,0)
                                    outcomes[scenario]+=1
                                    if scenario!="unapproved":
                                        count=phone.tap.call_count
                                        retry=runtime.execute(root,snapshot={"flow":flow},mode="test",
                                            build_actions=lambda _:{key:action},permit=grant)
                                        self.assertEqual(retry.get("errors"),{"request_used":1})
                                        self.assertEqual(phone.tap.call_count,count)
                                        outcomes["duplicates"]+=1
            self.assertEqual(outcomes,{"valid":24,"changed":24,"timeout":24,"duplicates":72,"unapproved":24})
            print("PUBLIC OFFLINE MATRIX",outcomes)

    def test_independent_search_review_and_export_matrix(self):
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);fixture=entry.EXAMPLES/"fixtures/review.json"
            for platform in ("douyin","xhs"):
                # real offline orchestration; never a cross-platform aggregate.
                for keyword,posts in (("骑行",1),("骑行",3),("unlikely-unmatched-0000",2)):
                    result=entry.launch(root,preset=platform+"_feedback",fixture=fixture,
                        params={"keyword":keyword,"posts":posts,"threads":1})
                    self.assertEqual(result["status"],"completed")
                    saved=archive.snapshot(root,result["run_id"])["data"]
                    self.assertTrue(all(item["platform"]==platform for item in saved["items"]))
                    self.assertTrue(all(row["platform"]==platform for row in saved["rows"]))
                    self.assertLessEqual(len(saved["items"]),posts)
                    self.assertTrue(Path(result["path"]).is_file())
                    book=load_workbook(result["path"],read_only=True)
                    try:self.assertGreaterEqual(len(book.sheetnames),3)
                    finally:book.close()
                    again=entry.launch(root,run_id=result["run_id"])
                    self.assertEqual(again["run_id"],result["run_id"])
            print("OFFLINE SEARCH: 6 independent search/comment/workbook and resume cases")


if __name__=="__main__":unittest.main()
