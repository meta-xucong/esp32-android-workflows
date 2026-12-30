"""No phone, account, third-party API or production credentials."""
import json
import tempfile
from io import BytesIO
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch,Mock
from xml.etree import ElementTree as ET

from phoneflow import runtime
from phoneflow.__main__ import parse_args
from phoneflow.assistant import public_review as pub, public_decisions as ai, public_evidence as ev
from phoneflow.device import hid_launcher as launcher, ble_navigation as ble, hid_control as hid
from phoneflow.device.hid_profile import Display
from phoneflow.device.queue import Foreground
from phoneflow.device.commands import HidUncertain,PhoneOwnerActive,StopRequested
from tests.test_m53_hid import bound_phone,Radio,LINK,XHS,DY,UI

POST=dict(platform="xhs",ref="p",author_name="作者",title="季节的颜色",keyword="公园",screen=1,search_screens=1)
DISPLAY=Display(1080,2400,410,902,26)
PTR=vars(DISPLAY)
ROOT='<hierarchy><node package="{}" bounds="[0,0][1080,2400]">{{}}</node></hierarchy>'.format(XHS)


def scene(*words):
    return ET.fromstring(ROOT.format("".join(
        f'<node package="{XHS}" text="{word}" class="android.widget.TextView" enabled="true" bounds="[20,{400+70*i}][860,{455+70*i}]"/>'
        for i,word in enumerate(words))))


def prior_results():
    tree=scene("返回","旧查询","全部删除","搜索")
    for node,box in zip(tree.find("node"),("[0,87][114,243]","[180,99][760,231]",
                                          "[769,99][841,231]","[864,99][1032,231]")):
        node.attrib.update(clickable="true",bounds=box)
    return tree


def search_card(*,count=1,blocking=False):
    child='<node clickable="true" text="关注" bounds="[550,500][1080,1320]"/>' if blocking else ""
    tile=f"""<node package="{XHS}" clickable="true" bounds="[550,480][1060,1520]">
           <node text="季节的颜色" bounds="[570,1310][1050,1390]"/>
           <node text="作者" clickable="true" bounds="[570,1410][730,1480]"/>{child}</node>"""
    return ET.fromstring(ROOT.format(tile*count))


def overview_tree(name="小红书",left=210,right=870):
    pkg="org.fixture.home"
    tree=scene("小红书")
    tree.find("node/node").set("bounds","[762,1383][945,1597]")
    tile=ET.SubElement(tree.find("node"),"node",clickable="true",bounds=f"[{left},332][{right},1935]")
    head=ET.SubElement(tile,"node",{"resource-id":"launcher:id/task_description",
                                   "bounds":f"[{left},332][{right},446]"})
    ET.SubElement(head,"node",text=name,bounds=f"[{left},364][{right},413]")
    for n in tree.iter("node"):n.set("package",pkg)
    return tree


class Provider:
    def __init__(self,*calls):
        self.calls=list(calls)
        self.requests=[]

    def complete(self,request,deadline):
        self.requests.append(request)
        name,args=self.calls.pop(0)
        return {k:request[k] for k in ("decision_id","task_epoch","task_id")}|dict(
            kind="call",actions=[dict(id="single",tool=name,args=args)])


class Job(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.p=bound_phone(pointer=PTR)
        self.p.owner_stamp=123
        self.p.hid.target(XHS)
        self.p.keyboard_visible=Mock(return_value=False)
        self.radio=Radio()
        self.s=pub.new_task("test","xhs","公开话题","",2,2,400,"local")
        self.config=pub.model.Settings("","",provider="harness",allow_private=True)
        self.cfg={"_binding":{"device_id":"test","stable":True},"_lock_key":"unit","ble_navigation":LINK|dict(pointer=PTR)}
        self.profile={"profile":{"style":"自然"}}
        self.provider=Provider()
        @contextmanager
        def target(alias,original,**kwargs):
            assert alias=="test"
            runtime.check_binding(original,self.cfg["_binding"])
            yield self.p,None
        self.job=pub.Review(self.root,self.root/"test.json",self.s,SimpleNamespace(target=target),
                            self.cfg["ble_navigation"],self.cfg,self.profile,self.config,self.provider,Event())
        self.job.check_binding=Mock()
        self.p._hid_modal_hint=False
        self.frame=pub.vision.Frame((b"0",b".Home",123),"data:image/jpeg;base64,Zm9v",(),(1080,2400))
        for item in (
            patch.object(ble,"serial_link",side_effect=lambda port:nullcontext(self.radio)),
            patch.object(pub,"Foreground",side_effect=lambda key:Foreground(key,self.root)),
            patch.object(pub.screen,"prepare",return_value=pub.screen.Screen(True,False,False)),
            patch.object(pub.screen,"read_screen",return_value=pub.screen.Screen(True,False,False)),
            patch.object(pub.vision,"observe",return_value=self.frame),
        ):
            item.start()
            self.addCleanup(item.stop)

    def test_end_to_end_uses_real_commander_and_hid_no_lock_during_requests(self):
        class MockAdapter:
            position=0
            visible=None

            def __init__(self,p,settings):
                self.p=p
                self.i=0

            def read_list(self):self.visible={"p":(POST,(200,380))}
            def select(self,ctx,ref):
                assert ctx.item["ref"]==ref=="p"
                self.p.tap(200,380)
                self.p.layout.return_value=scene("季节的颜色","作者")

            def require_view(self,tree):return tree

            def public_panel(self,post,tree):return (700,2220),75

            def read_panel(self):
                self.i+=1
                if self.i==1:
                    self.p.layout.return_value=scene("分享照片给","保密联系人","取消")
                    return self.p.layout.return_value
                if self.i==2:return scene("画画的人","好漂亮","图片")
                return scene("第二位","风吹得正好")

            def public_rows(self,post,tree):
                return [dict(id="row2",post_ref="p",commenter_name="第二位",text="风吹得正好")] if self.i==3 else []

        self.p.layout=Mock(return_value=ET.fromstring(UI.format(XHS)))
        provider=Provider(("review.search",{"keyword":"sky"}),("review.choose",{"number":1,"reason":"符合主题"}),
                 ("ui.leave",{}),("review.read",{"rows":'[[1,2,3,0,"一片蓝天"]]'}),
                 ("review.draft",{"items":'[[1,"像把天空装进口袋了","对应蓝天"]]'}))
        def complete(*args):
            test=Foreground("unit",self.root)
            self.assertTrue(test.try_acquire())
            test.release()
            return provider.complete(*args)
        self.provider.complete=complete
        with patch.dict(pub.APPS,{"xhs":MockAdapter}):
            self.job.run()
        self.assertEqual(self.s["status"],"done")
        self.assertEqual(self.s["sent"],0)
        self.assertEqual(self.s["completed_pages"],2)
        self.assertEqual([r["text"] for r in self.s["comments"]],["好漂亮","风吹得正好"])
        self.assertEqual(self.s["drafts"][0]["comment_id"],self.s["comments"][0]["id"])
        self.assertEqual([a[0] for a in self.radio.ops],["tap","type","key","tap","tap","key","point","wheel"])
        self.assertEqual(self.radio.ops[5],["key","ESCAPE"])
        self.assertNotIn("保密联系人",json.dumps(provider.requests,ensure_ascii=False))
        self.assertEqual(provider.requests[3]["last_result"][0]["tool"],"ui.inspect")
        self.assertNotIn("base64",self.job.path.read_text("utf8"))
        self.assertFalse(any("input keyevent" in a[-1] or "input tap" in a[-1] for a in self.p.transport.calls))

    def test_single_platform_read_only_entry(self):
        args=parse_args(["public-review","--device","lab","--app","douyin","--configured","--goal","本机拟稿"])
        self.assertFalse(hasattr(args,"send"))
        self.assertEqual(args.pages,2)

    def test_desktop_canonical_paging_and_gesture_with_no_consumer(self):
        self.p.transport.package=DY
        self.radio.s["consumer"]=0
        home=("org.fixture.home","org.fixture.home.Home")
        page1=ET.fromstring(UI.format(home[0]).replace("搜索","第1页，共2页"))
        page2=ET.fromstring(UI.format(home[0]).replace("搜索","小红书"))
        self.p.layout=Mock(side_effect=[page1,page2])
        prev=self.radio.write
        def write(line):
            r=prev(line)
            if b" drag " in line:self.p.transport.package=home[0]
            return r
        self.radio.write=write
        self.p.hid.open_app(XHS)
        self.assertEqual([a[0] for a in self.radio.ops],["drag","drag","tap"])
        self.assertEqual(launcher.canonical((home[0],".Home")),home)

    def test_switcher_uses_only_matching_front_card_not_icon_behind(self):
        self.p.transport.package="org.fixture.home"
        self.p.layout=Mock(return_value=overview_tree())
        self.s.update(stage="launch",keyword="sky")
        self.provider.calls=[("ui.recent",{})]
        with self.job.device():self.job.step()
        self.assertEqual(self.s["stage"],"seek")
        self.assertEqual(self.radio.ops,[["tap",DISPLAY.gesture("tap",540,1190).payload]])
        self.assertTrue(self.provider.requests[0]["context"]["target_card_available"])
        pub.vision.observe.assert_not_called()

    def test_switcher_offscreen_preview_or_other_name_cannot_open(self):
        self.p.transport.package="org.fixture.home"
        for tree in (overview_tree(left=990,right=1080),overview_tree("其他应用")):
            self.assertEqual(launcher.overview(tree,"org.fixture.home",XHS,DISPLAY),(True,None))
        self.p.layout=Mock(return_value=overview_tree("本地私密卡片713"))
        self.s.update(stage="launch",keyword="sky")
        self.provider.calls=[("ui.recent",{}),("ui.recent",{})]
        with self.job.device(),self.assertRaisesRegex(ble.LinkError,"invalid_decision"):self.job.step()
        self.assertFalse(self.radio.ops)
        self.assertNotIn("本地私密卡片713",str(self.provider.requests))

    def test_swapped_task_preview_never_clicked(self):
        self.p.transport.package="org.fixture.home"
        self.p.layout=Mock(side_effect=[overview_tree(),overview_tree(),overview_tree("陌生页面")])
        self.s.update(stage="launch",keyword="sky")
        self.provider.calls=[("ui.recent",{})]
        with self.job.device(),self.assertRaisesRegex(hid.HidUnavailable,"foreground_changed"):self.job.step()
        self.assertFalse(self.radio.ops)

    def test_board_unknown_after_click_keeps_flight(self):
        self.radio.partial=True
        self.s["stage"]="seek"
        self.p.layout=Mock(return_value=ET.fromstring(UI.format(XHS)))
        with self.assertRaises(HidUncertain):
            self.job.run()
        self.assertEqual(self.s["flight"],"tap")
        self.assertEqual(len(self.radio.ops),1)

    def test_relocate_only_original_post_once_using_same_card(self):
        tree=search_card()
        post,old=next(pub.Xiaohongshu.cards(tree))
        self.s.update(stage="detail",post=post)
        self.provider.calls=[("review.relocate",{}),("ui.wait",{})]
        self.p.layout=Mock(return_value=tree)
        with self.job.device():
            alt=self.job.app.alternate_card(tree,post)
            self.assertNotEqual(alt,old)
            self.job.interrupt("LayoutUnavailable",tree=tree)
            self.job.interrupt("LayoutUnavailable",tree=tree)
        self.assertEqual(self.s["post"],post)
        self.assertEqual(self.s["stage"],"detail")
        self.assertEqual([x[0] for x in self.radio.ops],["tap"])
        self.assertNotIn("review.relocate",[x["id"] for x in self.provider.requests[-1]["available_tools"]])

    def test_bound_browsing_initial_click_on_cover_not_bottom_caption(self):
        tree=search_card()
        tile=tree.find("node/node")
        tile.set("bounds","[550,1400][1060,2390]")
        tile[0].set("bounds","[570,2140][1050,2260]")
        tile[1].set("bounds","[570,2260][730,2360]")
        ET.SubElement(tile,"node",clickable="true",text="点赞",bounds="[890,2200][1060,2390]")
        post,caption=next(pub.Xiaohongshu.cards(tree))
        self.p.layout=Mock(return_value=tree)
        with self.job.device():
            app=self.job.app
            app.read_list()
            point=app.visible[post["ref"]][1]
            self.assertLess(point[1],2000)
            self.assertNotEqual(point,app.alternate_card(tree,post))
            self.assertGreater(caption[1],2100)
            app.position=1
            app.select(SimpleNamespace(item=dict(post,screen=1,search_screens=1),attempt=1),post["ref"])
            self.assertEqual(self.radio.ops[0],["tap",DISPLAY.gesture("tap",*point).payload])

    def test_no_caption_fallback_when_cover_has_nearby_social_button(self):
        tree=search_card()
        tile=tree.find("node/node")
        post,caption=next(pub.Xiaohongshu.cards(tree))
        self.p.layout=Mock(return_value=tree)
        with self.job.device():
            app=self.job.app
            x,y=app.cover_point(tree,post,caption)
            ET.SubElement(tile,"node",text="点赞 233",bounds=f"[{x+12},{y-16}][{x+74},{y+12}]")
            app.read_list()
            self.assertFalse(app.visible)
            self.assertFalse(self.radio.ops)

    def test_video_card_full_media_child_accepted_without_allowing_nested_interactions(self):
        tree=ET.fromstring(f"""<hierarchy><node package="{DY}" bounds="[0,0][1080,2400]">
        <node package="{DY}" clickable="true" bounds="[12,522][534,1486]">
        <node package="{DY}" class="android.view.View" clickable="true" bounds="[12,522][534,1218]"/>
        <node package="{DY}" resource-id="a:id/desc" text="测试标题" bounds="[36,1242][510,1357]"/>
        <node package="{DY}" text="原作者" bounds="[36,1381][320,1462]"/>
        <node package="{DY}" clickable="true" content-desc="未点赞，喜欢22，按钮" bounds="[337,1381][510,1462]"/>
        </node></node></hierarchy>""")
        app=pub.Douyin(self.p,{})
        post,point=next(app.cards(tree))
        self.assertTrue(600<app.cover_point(tree,post,point)[1]<1100)
        view=tree.find("node/node/node")
        view.set("content-desc","关注")
        self.assertIsNone(app.cover_point(tree,post,point))
        view.set("content-desc","")
        ET.SubElement(view,"node",clickable="true",bounds="[150,700][380,1060]")
        self.assertIsNone(app.cover_point(tree,post,point))

    def test_only_own_focused_result_keyword_permitted_without_keyboard(self):
        self.s.update(stage="results",keyword="词")
        tree=scene("词")
        edit=tree.find("node/node")
        edit.attrib.update({"class":"android.widget.EditText","focused":"true","bounds":"[50,99][780,201]"})
        with self.job.device(),patch.object(self.p,"focused_component",return_value=(b"0",b".SearchResults")):
            self.assertEqual(self.job.surface(tree)[1],"content")
            self.p.keyboard_visible.return_value=True
            self.assertEqual(self.job.surface(tree)[1],"editor")
            self.p.keyboard_visible.return_value=False
            edit.set("text","外部输入")
            self.assertEqual(self.job.surface(tree)[1],"editor")
            self.assertFalse(self.radio.ops)

    def test_submit_already_resolved_does_not_type_or_search_again(self):
        self.s.update(stage="field",keyword="公园")
        tree=search_card()
        header=ET.SubElement(tree.find("node"),"node",{"package":XHS,"text":"公园",
                "class":"android.widget.TextView","bounds":"[180,99][760,231]"})
        self.provider.calls=[("review.results",{})]
        with self.job.device(),patch.object(self.p,"focused_component",return_value=(b"0",b".SearchResults")):
            self.job.interrupt("EditorUnavailable",tree=tree)
            self.assertEqual(self.s["stage"],"choose")
            self.assertEqual(self.s["candidates"][0]["title"],"季节的颜色")
            self.assertFalse(self.radio.ops)
            self.s.update(stage="field")
            header.set("text","其他查询")
            self.assertFalse(self.job.existing_results(tree))
            header.set("text","公园")
            self.s["post"]=POST
            self.assertFalse(self.job.existing_results(tree))

    def test_relocate_denies_hidden_control_duplicate_or_moved_identity(self):
        tree=search_card()
        post,_=next(pub.Xiaohongshu.cards(tree))
        self.s.update(stage="detail",post=post)
        self.provider.calls=[("review.relocate",{})]
        self.p.layout=Mock(return_value=search_card(count=2))
        with self.job.device():
            for item in (dict(post,author_name="其他"),dict(post,ref="不同"),dict(post,title="其他")):
                self.assertIsNone(self.job.app.alternate_card(tree,item))
            self.assertIsNone(self.job.app.alternate_card(search_card(blocking=True),post))
            with self.assertRaisesRegex(ble.LinkError,"scene_changed"):
                self.job.interrupt("LayoutUnavailable",tree=tree)
        self.assertFalse(self.radio.ops)

    def test_cold_start_settles_on_target_without_repeating_icon(self):
        self.s.update(stage="launch",keyword="sky")
        with self.job.device(),patch.object(self.p,"launch") as launch,patch.object(self.p,"pause") as pause:
            self.job.step()
            pause.assert_called_once_with(1.6)
            self.p.transport.package="org.fixture.transition"
            pause.side_effect=lambda seconds:setattr(self.p.transport,"package",XHS)
            self.job.launch(rejoining=True)
            self.job.launch(rejoining=True)
            self.assertEqual(pause.call_count,2)
            self.assertLessEqual(pause.call_args.args[0],3)
            launch.assert_called_once_with(XHS)
        self.assertEqual(self.s["stage"],"seek")
        self.assertFalse(self.radio.ops)

    def test_cold_start_wait_cancel_preserves_pending_search(self):
        self.s.update(stage="seek",keyword="sky")
        self.job.launch_deadline=time.monotonic()+3
        with self.job.device(),patch.object(self.p,"pause",side_effect=StopRequested),self.assertRaises(StopRequested):
            self.job.launch(rejoining=True)
        self.assertEqual(self.s["stage"],"seek")
        self.assertFalse(self.radio.ops)

    def test_cold_start_never_touches_another_app_after_wait(self):
        self.s.update(stage="seek",keyword="sky")
        self.job.launch_deadline=time.monotonic()+3
        self.p.transport.package="org.fixture.private"
        with self.job.device(),patch.object(launcher,"external_surface",return_value=None),patch.object(self.p,"pause") as pause:
            with self.assertRaisesRegex(ble.LinkError,"foreground_changed"):self.job.launch(rejoining=True)
            pause.assert_called_once()
        self.assertFalse(self.provider.requests)
        self.assertFalse(self.radio.ops)

    def test_restore_foreground_keeps_stage_and_refuses_private_app(self):
        self.s.update(stage="detail",post=POST)
        self.p.transport.package="org.fixture.home"
        self.p.layout=Mock(return_value=ET.fromstring(UI.format("org.fixture.home").replace("搜索","小红书")))
        with self.job.device():
            self.job.launch(rejoining=True)
            self.assertEqual((self.s["stage"],self.s["post"]),("detail",POST))
            self.p.transport.package="org.private.other"
            with patch.object(launcher,"external_surface",return_value=None),self.assertRaisesRegex(ble.LinkError,"foreground_changed"):
                self.job.launch(rejoining=True)
        self.assertEqual([x[0] for x in self.radio.ops],["tap"])
        self.assertEqual(self.s["reentries"],1)

    def test_refused_reentry_keeps_reason_without_counting_motion(self):
        self.s.update(stage="detail",post=POST)
        self.p.transport.package="org.fixture.home"
        with patch.object(self.p,"launch",side_effect=hid.HidUnavailable("no_hid_permit")):
            with self.assertRaisesRegex(ble.LinkError,"no_hid_permit"):self.job.run()
        self.assertEqual(self.s.get("reentries",0),0)
        self.assertIsNone(self.s["flight"])
        self.assertFalse(self.radio.ops)

    def test_old_public_app_rejoin_before_search_only(self):
        self.p.transport.package=DY
        self.s.update(stage="seek",keyword="sky")
        self.provider.calls=[("ui.home",{})]
        with self.job.device(),patch.object(self.p,"launch") as launch:
            self.job.launch(rejoining=True)
            launch.assert_called_once_with(XHS)
            self.assertEqual(self.s["stage"],"seek")
            self.s.update(stage="read",post=POST)
            with self.assertRaisesRegex(ble.LinkError,"foreground_changed"):self.job.launch(rejoining=True)
        pub.vision.observe.assert_not_called()
        self.assertEqual(len(self.provider.requests),1)

    def test_launch_rejoin_never_enters_an_editor_or_private_screen(self):
        self.s.update(stage="seek")
        for comp in [(DY,".MessageActivity"),(DY,".Login"),(DY,".Camera")]:
            with self.job.device(),patch.object(pub.obs,"foreground",return_value=comp):
                with self.assertRaisesRegex(ble.LinkError,"foreground_changed"):self.job.launch(rejoining=True)
        self.assertFalse(self.provider.requests)
        self.assertFalse(self.radio.ops)

    def test_research_from_registered_browser_home_without_reading_browser(self):
        self.s.update(stage="launch",keyword="sky")
        self.p.transport.package="org.fixture.web"
        self.provider.calls=[("ui.home",{})]
        self.radio.s["consumer"]=0
        shell=self.p.shell
        def metadata(*args,**kw):
            if args==launcher.BROWSER_QUERY:return b"  org.fixture.web/.Dispatch\n"
            return shell(*args,**kw)
        self.p.shell=metadata
        self.p.layout=Mock(return_value=ET.fromstring(UI.format("org.fixture.home").replace("搜索","小红书")))
        prev=self.radio.write
        def write(line):
            r=prev(line)
            if b" drag " in line:self.p.transport.package="org.fixture.home"
            return r
        self.radio.write=write
        with self.job.device():self.job.step()
        self.assertEqual(self.s["stage"],"seek")
        self.assertEqual(self.s["actions"],2)
        self.assertEqual([x[0] for x in self.radio.ops],["drag","tap"])
        self.p.layout.assert_called_once()
        self.assertNotIn("org.fixture.web",str(self.provider.requests))
        pub.vision.observe.assert_not_called()

    def test_foreground_changed_after_home_decision_no_action(self):
        self.p.transport.package="org.fixture.changed"
        with self.assertRaises(hid.HidUnavailable):
            launcher.open_app(self.p.hid,XHS,leave_external=("org.fixture.web",".Home"))
        self.assertFalse(self.radio.ops)

    def test_browser_query_is_read_only_and_narrow(self):
        import shlex
        cmd=shlex.join(launcher.BROWSER_QUERY)
        hid.auxiliary(("shell",cmd),None)
        for forged in (cmd+" -n evil",cmd.replace("example.invalid","host"),cmd.replace("query-activities","start")):
            with self.assertRaises(hid.HidUnavailable):hid.auxiliary(("shell",forged),None)
        for name in ("PasswordActivity","CameraActivity","AccountAuth"):
            self.assertIsNone(launcher.external_surface(self.p,("org.fixture.web",name)))
        self.p.keyboard_visible.return_value=True
        self.assertIsNone(launcher.external_surface(self.p,("org.fixture.web","Main")))

    def test_offline_then_provider_timeout_during_last_page_preserves_pending(self):
        self.s.update(post=POST,stage="read",page=2,completed_pages=1,
                      comments=[dict(id="first",text="已完成",post_ref="p",screen=1)])
        self.job.stop.wait=Mock(return_value=False)
        @contextmanager
        def device():
            if not self.s["events"]:raise ble.LinkError("offline")
            yield self.p
        self.job.device=device
        def step():
            self.assertEqual(self.s["page"],2)
            self.job.consume([dict(id="last",text="第二屏",post_ref="p")])
        self.job.step=Mock(side_effect=step)
        def reply(*args):
            if self.s["calls"]==1:raise pub.model.ModelTimeout()
            return Provider(("review.draft",dict(items='[[2,"第二屏有点意思","接话"]]'))).complete(*args)
        self.provider.complete=reply
        with patch.object(pub.navigation,"_reconnect_observer") as reconnect:
            self.job.run()
        reconnect.assert_called_once()
        self.job.step.assert_called_once()
        self.assertEqual(self.s["drafts"][0]["comment_id"],"last")
        self.assertEqual([r["id"] for r in self.s["comments"]],["first","last"])
        self.assertFalse(self.radio.ops)

    def test_human_and_existing_editor_are_never_overwritten(self):
        self.s.update(stage="field",keyword="sky")
        self.job.step=Mock(side_effect=pub.DraftInUse())
        with self.assertRaisesRegex(ble.LinkError,"existing_editor"):self.job.run()
        self.job.step.side_effect=PhoneOwnerActive()
        with self.assertRaises(PhoneOwnerActive):self.job.run()
        self.assertFalse(self.radio.ops)

    def test_resumed_activity_or_owner_changed_no_scroll(self):
        self.s.update(stage="scroll",post=POST,detail_scope="old",page=1)
        with self.assertRaisesRegex(ble.LinkError,"scene_changed"):self.job.run()
        self.assertFalse(self.radio.ops)

    def test_transient_lock_then_no_match_without_new_search(self):
        self.s.update(stage="choose",candidates=[POST])
        self.job.stop.wait=Mock(return_value=False)
        pub.screen.prepare.side_effect=[pub.screen.Screen(False,True,False),pub.screen.Screen(True,False,False)]
        self.provider.calls=[("review.skip",{"reason":"没有合适的作品"})]
        self.job.run()
        self.assertEqual(self.s["events"][0]["reason"],"locked")
        self.assertEqual(self.s["status"],"empty")
        self.assertFalse(self.radio.ops)

    def test_draft_budget_references_only_visible_sample(self):
        self.s.update(stage="draft",post=POST,comments=[dict(id=str(i),screen=1+i//16,
            text="标题"*240,commenter_name="读者",post_ref="p") for i in range(96)])
        self.provider.calls=[("review.draft",dict(items='[[96,"没看到","没看到"]]')),
                             ("review.draft",dict(items='[[1,"第一条","提到标题"]]'))]
        self.job.run()
        self.assertEqual(len(self.provider.requests),2)
        self.assertEqual(len(self.s["comments"]),96)
        self.assertEqual(self.s["drafts"][0]["comment_id"],"0")

    def test_protected_values_never_enter_visual_request(self):
        tree=scene("账户")
        tree.find(".//node/node").set("password","true")
        self.s.update(stage="read")
        with self.job.device(),self.assertRaisesRegex(ble.LinkError,"protected_screen"):
            self.job.interrupt("test",tree=tree)
        pub.vision.observe.assert_not_called()
        self.assertFalse(self.provider.requests)

    def test_prompt_never_authorizes_other_effects(self):
        self.provider.calls=[("reply.send",{}),("ui.tap",{"x":1})]
        with self.assertRaisesRegex(ble.LinkError,"invalid_decision"):
            self.job.ask([ai.PICK],{})
        self.assertFalse(self.radio.ops)

    def test_failed_close_approach_can_replan_without_repeating_the_press(self):
        self.s.update(stage="seek")
        pub.vision.observe.return_value=pub.replace(self.frame,controls=(("icon-1",(480,910)),))
        self.provider.calls=[("ui.close",dict(label="icon-1")),("ui.leave",{})]
        with self.job.device(),patch.object(pub.vision,"_act",side_effect=[hid.HidUnavailable("pointer_too_far"),None]) as act:
            self.job.interrupt("LayoutUnavailable",tree=scene("公开页面"))
            self.assertEqual(self.s["events"][-1]["event"],"unpressed")
            self.job.interrupt("LayoutUnavailable",tree=scene("公开页面"))
        self.assertEqual([c.args[-1]["intent"] for c in act.call_args_list],["close","leave"])
        self.assertEqual((self.s["attempts"],self.s["stage"]),(2,"seek"))
        self.assertFalse(self.radio.ops)

    def test_unpressed_recovery_cannot_swallow_unknown_or_changed_bond(self):
        for flight,error in (({"name":"tap"},hid.HidUnavailable("refused")),
                             (None,hid.HidUnavailable("wrong_phone")),(None,HidUncertain())):
            self.s["flight"]=flight
            with patch.object(self.job,"_resolve_interruption",side_effect=error) as call:
                with self.assertRaises(type(error)):self.job.interrupt("LayoutUnavailable")
                call.assert_called_once()
        self.assertFalse(self.s["events"])

    def test_stateless_recovery_replans_does_not_repeat_or_copy_pixels(self):
        self.s.update(stage="seek")
        frame=pub.replace(self.frame,controls=(("icon-1",(500,910)),))
        pub.vision.observe.return_value=frame
        self.provider.calls=[("ui.close",dict(label="icon-1")),("ui.close",dict(label="icon-1")),
                             ("ui.leave",{})]
        with self.job.device(),patch.object(pub.vision,"_act") as act:
            for _ in range(2):
                self.job.interrupt("LayoutUnavailable",tree=scene("无标题"))
        self.assertEqual([c.args[-1]["intent"] for c in act.call_args_list],["close","leave"])
        first,second,third=[r["context"] for r in self.provider.requests]
        self.assertNotIn("previous",first)
        self.assertEqual(second["previous"][0]["label"],"icon-1")
        self.assertNotIn("point",second["previous"][0])
        self.assertIn("correction",third)
        self.assertNotIn("base64",self.job.path.read_text("utf8"))
        self.assertEqual(self.s["stage"],"seek")

    def test_recovery_is_scoped_and_same_ordinal_can_move(self):
        self.s.update(stage="seek")
        old=pub.replace(self.frame,controls=(("icon-1",(480,910)),))
        self.job.recovery_choice("busy","content",old,"ui.close",{"label":"icon-1"})
        frame=pub.replace(self.frame,controls=(("icon-1",(810,310)),))
        self.provider.calls=[("ui.close",dict(label="icon-1")),("ui.wait",{})]
        self.job.ask([ai.CLOSE],dict(trigger="busy",surface="content"),frame=frame)
        self.job.advance("read",page=2)
        self.job.ask([ai.WAIT],dict(trigger="busy"))
        self.assertNotIn("previous",self.provider.requests[-1]["context"])

    def test_invented_close_label_cannot_be_recorded_or_dispatched(self):
        frame=pub.replace(self.frame,controls=(("icon-1",(480,910)),))
        self.provider.calls=[("ui.close",dict(label="支付")),("ui.close",dict(label="icon-99"))]
        with self.assertRaisesRegex(ble.LinkError,"invalid_decision"):
            self.job.ask([ai.CLOSE],dict(trigger="busy"),frame=frame)
        self.assertFalse(self.s["events"])
        self.assertFalse(self.radio.ops)

    def test_prior_toolbar_is_not_an_entry_even_during_relocation(self):
        toolbar=prior_results()
        self.p.layout=Mock(return_value=toolbar)
        nav=pub.hid_navigation
        with self.job.device():
            for offer in (None,("xhs","search")):
                token=nav.RELOCATE.set(offer)
                try:
                    with self.assertRaises(pub.LayoutUnavailable) as error:nav.find(self.p,"xhs","search")
                    self.assertIs(error.exception.tree,toolbar)
                finally:nav.RELOCATE.reset(token)
        self.assertEqual(self.p.layout.call_count,2)
        self.assertFalse(self.radio.ops)
        toolbar.find("node")[2].set("bounds","[769,300][841,440]")
        self.assertEqual(nav.search_bar(toolbar,XHS,DISPLAY),("related",None))
        toolbar.find("node")[0].set("text","其他")
        self.assertEqual(nav.search_bar(toolbar,XHS,DISPLAY),(None,None))

    def focused_query(self):
        tree=prior_results()
        tree.find("node")[2].set("visible-to-user","false")
        tree.find("node")[1].attrib.update({"class":"android.widget.EditText","focused":"true",
                                           "showing-hint-text":"true","text":"suggestion"})
        self.s.update(stage="seek",keyword="sky")
        self.p.focused_component=Mock(return_value=(b"0",b".GlobalSearchActivity"))
        return tree

    def test_focused_search_hint_resumes_without_clicking_the_suggestion(self):
        tree=self.focused_query()
        with self.job.device():
            self.job.interrupt("LayoutUnavailable",tree=tree)
            self.assertEqual(self.s["stage"],"field")
            self.assertFalse(self.radio.ops)
            self.p.layout=Mock(return_value=tree)
            self.job.step()
        self.assertEqual([op[0] for op in self.radio.ops],["type","key"])
        self.assertEqual(self.radio.ops[0][1],b"sky".hex())
        self.assertEqual(self.s["stage"],"results")

    def test_focused_search_with_new_typing_keeps_the_draft(self):
        tree=self.focused_query()
        with self.job.device():
            self.job.interrupt("LayoutUnavailable",tree=tree)
            tree.find("node")[1].attrib.update({"text":"human","showing-hint-text":"false"})
            self.p.layout=Mock(return_value=tree)
            with self.assertRaises(pub.DraftInUse):self.job.step()
        self.assertFalse(self.radio.ops)

    def test_ambiguous_focused_search_does_not_grant_input(self):
        for case in ("missing_hint","occupied","other_field","modal","no_button","wrong_activity"):
            tree=self.focused_query()
            root=tree.find("node")
            if case=="missing_hint":del root[1].attrib["showing-hint-text"]
            if case=="occupied":root[1].set("showing-hint-text","false")
            if case=="other_field":
                field=ET.SubElement(root,"node",dict(root[1].attrib))
                field.set("bounds","[180,1090][760,1220]")
            if case=="no_button":root[3].set("enabled","false")
            if case=="wrong_activity":self.p.focused_component.return_value=(b"0",b".DetailActivity")
            self.p.hid.interrupted_view=Mock(return_value=case=="modal")
            self.s["attempts"]=0
            with self.subTest(case=case),self.job.device():
                with self.assertRaisesRegex(ble.LinkError,"existing_editor|protected_editor"):
                    self.job.interrupt("LayoutUnavailable",tree=tree)
                self.assertEqual(self.s["stage"],"seek")
                self.assertFalse(self.radio.ops)

    def test_empty_search_landing_focuses_field_without_querying_or_clearing(self):
        tree=prior_results()
        field=tree.find("node")[1]
        field.attrib.update({"class":"android.widget.EditText","focused":"false","showing-hint-text":"true"})
        self.p.layout=Mock(return_value=tree)
        with self.job.device():
            hit=pub.hid_navigation.find(self.p,"xhs","search")
            self.assertEqual((hit.x,hit.y),(470,165))
            field.set("showing-hint-text","false")
            with self.assertRaises(pub.LayoutUnavailable):pub.hid_navigation.find(self.p,"xhs","search")
        self.assertFalse(self.radio.ops)

    def test_no_search_submit_on_old_detail_with_related_query(self):
        tree=prior_results()
        tree.find("node")[2].set("visible-to-user","false")
        tree.find("node")[1].set("clickable","false")
        self.p.layout=Mock(return_value=tree)
        self.s.update(stage="seek",keyword="new")
        self.provider.calls=[("ui.edge_back",{})]
        with self.job.device():
            with self.assertRaises(pub.LayoutUnavailable):pub.hid_navigation.find(self.p,"xhs","search")
            self.job.interrupt("LayoutUnavailable",tree=tree)
        self.assertEqual(self.s["edge_detail_round"],1)
        self.assertEqual([op[0] for op in self.radio.ops],["drag"])

    def test_edge_back_leaves_old_detail_then_old_results_once_each(self):
        detail=scene("")
        detail.find("node/node").attrib.update({"class":"android.widget.ImageView","clickable":"true",
                                                "bounds":"[45,144][75,198]"})
        self.s.update(stage="seek",keyword="new")
        original=pub.replace(self.frame,up=(45,144,75,198))
        self.provider.calls=[("ui.edge_back",{}),("ui.edge_back",{}),("ui.edge_back",{}),("ui.wait",{})]
        with self.job.device():
            pub.vision.observe.return_value=original
            self.p.layout=Mock(return_value=detail)
            self.job.interrupt("LayoutUnavailable",tree=detail)
            self.p.focused_component=Mock(return_value=(b"0",b".Search"))
            pub.vision.observe.return_value=self.frame
            old=prior_results()
            self.p.layout=Mock(return_value=old)
            for _ in range(2):self.job.interrupt("LayoutUnavailable",tree=old)
        self.assertEqual(self.radio.ops,[["drag",DISPLAY.gesture("drag",0,1128,end=(702,1128),ms=310).payload]]*2)
        self.assertEqual(self.s["stage"],"seek")
        self.assertEqual(self.s["events"][-1]["choice"],"ui.wait")

    def test_edge_back_blocked_on_changed_toolbar_and_selected_post(self):
        self.s.update(stage="field",keyword="new")
        self.provider.calls=[("ui.edge_back",{}),("ui.edge_back",{}),("ui.edge_back",{})]
        with self.job.device():
            self.p.focused_component=Mock(return_value=(b"0",b".Search"))
            self.p.layout=Mock(return_value=scene("内容变了"))
            with self.assertRaisesRegex(ble.LinkError,"scene_changed"):
                self.job.interrupt("EditorUnavailable",tree=prior_results())
            self.s.update(post=POST,stage="read")
            with self.assertRaisesRegex(ble.LinkError,"invalid_decision"):
                self.job.interrupt("LayoutUnavailable",tree=prior_results())
        self.assertFalse(self.radio.ops)

    def test_field_round_budget_survives_stage_switch(self):
        self.s.update(stage="field",keyword="new")
        for _ in range(4):self.job.trace("recovery",trigger="EditorUnavailable",choice="ui.leave")
        self.job.advance("seek")
        self.job.advance("field")
        with self.job.device(),self.assertRaisesRegex(ble.LinkError,"recovery_limit"):
            self.job.interrupt("EditorUnavailable",tree=scene("相关内容"))
        self.assertFalse(self.radio.ops)
        self.assertFalse(self.provider.requests)

    def test_native_unnamed_up_scoped_to_seek_and_fresh_icon(self):
        tree=scene("")
        node=tree.find("node/node")
        node.attrib.update({"class":"android.widget.ImageView","clickable":"true","bounds":"[45,144][75,198]"})
        box=ev.anonymous_up(ev.visible(tree,XHS),DISPLAY)
        self.assertEqual(box,(45,144,75,198))
        self.s.update(stage="seek")
        self.p.layout=Mock(return_value=tree)
        frame=pub.replace(self.frame,up=box)
        pub.vision.observe.side_effect=[frame,frame,frame,self.frame]
        self.provider.calls=[("ui.up",{}),("ui.up",{})]
        with self.job.device():
            self.job.interrupt("LayoutUnavailable",tree=tree)
            with self.assertRaisesRegex(ble.LinkError,"scene_changed"):
                self.job.interrupt("LayoutUnavailable",tree=tree)
        self.assertEqual(self.radio.ops,[["tap",DISPLAY.gesture("tap",60,171).payload]])
        node.set("text","关注")
        self.assertIsNone(ev.anonymous_up(ev.visible(tree,XHS),DISPLAY))

    def test_stale_model_or_changed_binding_never_gets_a_device_action(self):
        def stale(request,deadline):
            return Provider(("ui.leave",{})).complete(request,deadline)|{"task_epoch":0}
        self.provider.complete=stale
        with self.assertRaisesRegex(ble.LinkError,"invalid_decision"):
            self.job.ask([ai.LEAVE],{})
        self.provider.complete=Provider(("ui.leave",{})).complete
        self.job.check_binding.side_effect=[None,ble.LinkError("scope_changed")]
        with self.assertRaisesRegex(ble.LinkError,"scope_changed"):
            self.job.ask([ai.LEAVE],{})
        self.assertFalse(self.radio.ops)

    def test_external_model_contract_without_network(self):
        config=SimpleNamespace(provider="openai",model="offline",max_output=500,
            endpoint="http://127.0.0.1:2345/unused",allow_social_private=True)
        api=pub.model.OpenAIModel(config,key="")
        api.opener=Mock()
        def answer(request,timeout):
            content=json.loads(request.data)["messages"][-1]["content"]
            self.assertEqual([c["type"] for c in content],["text","text","image_url"])
            self.assertNotIn("base64",content[0]["text"])
            self.assertEqual(content[-1]["image_url"]["url"],self.frame.image)
            actual=json.loads(content[0]["text"])
            self.assertEqual(actual["context"]["scope"],"public_review")
            decision=Provider(("review.read",{"rows":'[[1,2,0,0,""]]'})).complete(actual,timeout)
            return BytesIO(json.dumps({"choices":[{"message":{"content":json.dumps(decision)}}]}).encode())
        api.opener.open.side_effect=answer
        self.job.provider=api
        self.s.update(post=POST,stage="read")
        tokens=ev.fragments(ev.visible(scene("甲","原文"),XHS),DISPLAY)
        _,_,rows=self.job.ask([ai.READ],dict(fragments=ev.evidence(tokens,DISPLAY)),frame=self.frame,tokens=tokens)
        self.assertEqual(rows[0]["text"],"原文")
        config.allow_social_private=False
        with self.assertRaises(pub.model.ModelUnavailable):
            self.job.ask([ai.READ],{},frame=self.frame,tokens=tokens)
        api.opener.open.assert_called_once()

    def test_forbidden_recipient_gesture_rejected_without_screenshot(self):
        self.s.update(stage="read")
        self.provider.calls=[("ui.close",{"label":"联系人"}),("ui.scroll",{})]
        with self.job.device(),self.assertRaisesRegex(ble.LinkError,"invalid_decision"):
            self.job.interrupt("unexpected",tree=scene("转发笔记到","复制链接","敏感昵称"))
        self.assertNotIn("敏感昵称",json.dumps(self.provider.requests,ensure_ascii=False))
        self.assertFalse(self.radio.ops)
        pub.vision.observe.assert_not_called()

    def test_launcher_unknown_frame_is_journalled(self):
        self.p.transport.package=DY
        self.radio.partial=True
        self.s.update(stage="launch",keyword="sky")
        with self.assertRaises(HidUncertain):self.job.run()
        self.assertIsNotNone(json.loads(self.job.path.read_text("utf8"))["flight"])
        self.assertEqual(len(self.radio.ops),1)

    def test_command_rejects_unknown_target(self):
        self.s["candidates"]=[POST]
        for i in (0,2):
            with self.assertRaises(pub.orchestrator.Invalid):
                ai.validate("review.choose",{"number":i},self.s)

    def test_guard_stop_before_return_never_accepts_read(self):
        def complete(*args):
            self.job.stop.set()
            return Provider(("review.search",{"keyword":"test"})).complete(*args)
        self.provider.complete=complete
        with self.assertRaises(pub.orchestrator.Stopped):self.job.run()
        self.assertFalse(self.s["keyword"])

    def test_untrusted_goal_does_not_override_grants(self):
        for keyword in ("a\nb","https://example.org","@name","12345678"):
            with self.assertRaises(pub.orchestrator.Invalid):
                ai.validate("review.search",{"keyword":keyword},self.s)


class Evidence(TestCase):
    def test_photo_public_only_accepts_adjacent_matching_heading_and_caption(self):
        from phoneflow.adapters.xhs_live import photo_public_title
        from phoneflow.adapters.composer import title_matches
        head,body="怎样拍出清晰的剪影","第一步对准远处的光线并保持构图不变"
        card=dict(POST,title=head+" "+body)
        tree=scene("作者",head+"📸","第一步对准远处的光线\n并保持构图不变")
        self.assertTrue(photo_public_title(card,tree,[card]))
        self.assertFalse(title_matches(card["title"],head+"📸"))
        self.assertFalse(photo_public_title(card,tree,[card,dict(card,ref="other")]))
        self.assertFalse(photo_public_title(card,scene("作者",head+"📸","另外一篇作品也使用这个标题"),[card]))
        self.assertFalse(photo_public_title(card,scene("别人",head+"📸",body),[card]))
        self.assertFalse(photo_public_title(card,scene("作者",head+"二📸",body),[card]))
        tree.find("node")[2].set("bounds","[20,1600][860,1855]")
        self.assertFalse(photo_public_title(card,tree,[card]))

    def test_left_chevron_light_dark_and_impostors(self):
        for background in (0,255):
            for shape in ("left","right","line","cross"):
                buf=bytearray([background]*120*120*4)
                for y in range(24,78):
                    offset=abs(y-51)
                    x={"left":33+offset,"right":59-offset,"line":40,"cross":59-offset}[shape]
                    for i in ([x,33+offset] if shape=="cross" else [x]):
                        buf[(y*120+i)*4:(y*120+i+2)*4]=bytes([255-background])*8
                self.assertEqual(ev.chevron(120,120,buf,(32,24,62,78)),shape=="left")

    def photo(self,y,visible,invert=False):
        w,h=300,460
        buf=bytearray(w*h*4)
        for j in range(y,y+visible):
            for i in range(50,250):
                value=(i*3+(j-y)*2)%255
                if invert:value=255-value
                idx=4*(j*w+i)
                buf[idx:idx+3]=bytes([value]*3)
        return ev.photo_mark(w,h,buf,(50,y,250,y+visible))

    def test_scrolled_picture_and_reply_keep_one_correct_parent(self):
        marks=[self.photo(375,84),self.photo(96,190)]
        self.assertTrue(ev.matching_photos(*marks))
        def group(i):
            return [ev.Token("名字",(),"text"),ev.Token("睡姿",(),"text"),
                ev.Token("图",(),"photo",marks[i]),ev.Token("回复者",(),"text"),ev.Token("答复",(),"text")]
        before=ev.linked_rows('[[1,2,3,0,"半幅"]]',group(0),POST,1)
        after=ev.linked_rows('[[1,2,3,0,"完整"],[4,5,0,1,""]]',group(1),POST,2)
        rows,dups=ev.merge(json.loads(json.dumps(before)),after,POST,2)
        self.assertEqual((len(rows),dups,rows[0]["context"]),(2,1,"完整"))
        self.assertEqual(rows[1]["parent_id"],before[0]["id"])
        self.assertEqual(before[0]["context"],"半幅")

    def test_matching_caption_different_photo_or_sparse_region_stay_separate(self):
        first=self.photo(290,90)
        r=dict(id="x",text="同文",commenter_name="同名",post_ref="p",screen=1,image=True,photo_mark=first)
        for other in (self.photo(96,170,True),self.photo(96,16),self.photo(330,90),()):
            rows,n=ev.merge([r],[dict(r,id="y",photo_mark=other)],POST,2)
            self.assertEqual((len(rows),n),(2,0))
        self.assertFalse(ev.photo_mark(80,100,bytes(80*100*4),(0,0,80,100)))

    def test_same_image_cannot_override_distinct_threads_or_identity(self):
        r=dict(id="x",text="同文",commenter_name="同名",post_ref="p",screen=1,
               parent_id="aa",commenter_ref="user1",image=True,photo_mark=self.photo(290,90))
        for forged in (dict(parent_id="bb"),dict(commenter_ref="user2")):
            self.assertEqual(ev.merge([r],[dict(r,id="z",**forged)],POST,2)[1],0)
        with self.assertRaisesRegex(ble.LinkError,"conflicting_source"):
            ev.merge([r],[dict(r,text="替换原话")],POST,2)

    def test_grounded_and_cross_page_overlap(self):
        tokens=ev.fragments(ev.visible(scene("甲","原文","图片","乙","回复原文"),XHS),DISPLAY)
        rows=ev.linked_rows('[[1,2,3,0,"晴天"],[4,5,0,1,""]]',tokens,POST,1)
        second=ev.linked_rows('[[4,5,0,0,""]]',tokens,POST,2)
        result,n=ev.merge(rows,second,POST,2)
        self.assertEqual((len(result),n),(2,1))
        self.assertEqual(result[1]["parent_id"],rows[0]["id"])

    def test_number_binding_and_no_made_up_quotes(self):
        t=ev.fragments(ev.visible(scene("昵称","正文","图片"),XHS),DISPLAY)
        for row in ([1,True,0,0,""],[1,"fake",0,0,""],[1,0,0,0,"invented"],[0,3,0,0,""],
                    [1,4,0,0,""],[1,2,0,1,""],[1,2,1,0,""]):
            with self.assertRaises(pub.orchestrator.Invalid):
                ev.linked_rows(json.dumps([row]),t,POST,1)

    def test_same_text_different_threads_are_not_merged(self):
        r=dict(id="x",text="谢谢",commenter_name="同名",parent_id="a",post_ref="p",screen=1)
        rows,n=ev.merge([r],[dict(r,id="y",parent_id="b")],POST,2)
        self.assertEqual((len(rows),n),(2,0))
        with self.assertRaises(ble.LinkError):ev.merge([r],[dict(r,post_ref="other")],POST,2)

    def test_cannot_duplicate_a_draft_or_select_absent_row(self):
        for raw in ('[[0,"a","b"]]','[[1,"a","b"],[1,"c","d"]]','[[true,"c","d"]]','[[1,"x","y","send"]]'):
            with self.assertRaises(pub.orchestrator.Invalid):ev.drafted(raw,[dict(id="a",text="t")],2)

    def test_unknown_collections_excluded_from_private_and_editor_surfaces(self):
        for t,result in ((scene("发送给好友","联系人"),"recipient_sheet"),(scene("确认支付"),"protected")):
            self.assertEqual(ev.surface(ev.visible(t,XHS)),result)

    def test_page_number_variants_and_unknown_desktop(self):
        for title,n in (("Page 2 of 5",(2,5)),("第1页，共2页",(1,2)),("相册",None)):
            self.assertEqual(launcher.page(scene(title),XHS),n)

    def test_malformed_budget(self):
        with self.assertRaises(ValueError):pub.new_task("d","xhs","goal","",12,2,180,"s")
