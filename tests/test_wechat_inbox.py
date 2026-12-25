import json
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory

from phoneflow import offline
from phoneflow.adapters import wechat_inbox as inbox
from phoneflow.device.android import LayoutUnavailable
from phoneflow.storage import open_store

PKG = "com.tencent.mm"


def node(parent, *, name="", desc="", kind="android.widget.TextView",
         rid="", box="[10,100][500,180]", package=PKG):
    return ET.SubElement(parent, "node", {"text": name, "content-desc": desc, "class": kind,
                          "resource-id": ("com.tencent.mm:id/" + rid) if rid else "",
                          "bounds": box, "package": package})


def page(*items, tabs=True, missing_title=False):
    root = ET.Element("hierarchy")
    frame = node(root, box="[0,0][1080,1920]")
    view = node(frame, kind="androidx.recyclerview.widget.RecyclerView", rid="conversation_list",
                box="[0,120][1080,1750]")
    for name, badge, role in items:
        row = node(view, desc=role)
        node(row, name=name, rid="" if missing_title else "conversation_title")
        node(row, name="客户正文 9条未读消息，不能算角标")
        node(row, desc="9条未读消息", rid="conversation_preview")
        if badge == "dot":
            node(row, rid="unread_dot")
        elif badge is not None:
            node(row, desc=badge, rid="unread_badge")
    if tabs:
        for text in ("微信", "通讯录", "发现", "我"):
            node(frame, name=text, box="[10,1800][140,1900]")
    return root


class FakePhone:
    def __init__(self, *screens):
        self.screens = iter(screens)
        self.moves = []
    def layout(self):
        return next(self.screens)
    def pause(self, seconds):
        pass
    def swipe(self, *args):
        self.moves.append(args)
    def tap(self, *args):
        raise AssertionError("Scanning must not open a chat")


class InboxTests(unittest.TestCase):
    def test_visible_turn_and_unique_handled_snapshot(self):
        with TemporaryDirectory() as tmp:
            w=Path(tmp);name="测试";inbox.save_scope(w,"device","main",[name])
            row=lambda role,text:{"speaker":role,"text":text}
            old={"messages":[row("customer","旧问题"),row("operator","旧回答")],"unclassified_lines":0,"unread_boundary":"unknown"}
            inbox.mark(w,"device","main",{name:(1,"pending")})
            rev=inbox.store_context(w,"device","main",name,old)
            inbox.finish(w,"device","main",name,rev,"submitted")
            inbox.mark(w,"device","main",{name:(2,"pending")})
            newer={**old,"messages":old["messages"]+[row("customer","新问题"),row("customer","再补充一条")]}
            rev2=inbox.store_context(w,"device","main",name,newer)
            data=inbox.get_context(w,"device","main",name)
            self.assertEqual(data["new_visible_start"],2);self.assertEqual(data["current_turn_start"],2)
            self.assertEqual(data["unread_boundary"],"unknown")
            self.assertEqual(inbox.store_context(w,"device","main",name,newer),rev2)
            self.assertEqual(inbox.get_context(w,"device","main",name)["new_visible_start"],2)
            ambiguous={**newer,"messages":old["messages"]+newer["messages"]}
            self.assertIsNone(inbox.new_after_handled(old,ambiguous))
            self.assertIsNone(inbox.new_after_handled(old,{**newer,"unclassified_lines":1}))
            self.assertIsNone(inbox.visible_customer_turn({"messages":[row("customer","重复")]}))
            self.assertIsNone(inbox.visible_customer_turn({**newer,"unclassified_lines":1}))

    def test_media_outside_overlap_preserves_real_history_and_turn(self):
        from phoneflow.adapters.wechat_context_visual import join_older,collect_history
        from phoneflow.assistant.wechat_reply import customer_text_ready
        c=lambda text:{"speaker":"customer","text":text}
        o=lambda text:{"speaker":"operator","text":text}
        image={"speaker":"customer","type":"image","text":None}
        file={"speaker":"operator","type":"file","text":None}
        old=[o("old"),file,c("A"),c("B")]
        new=[c("A"),c("B"),image,c("C")]
        self.assertEqual(join_older(old,new),old[:2]+new)
        result=collect_history(new,0,lambda:(old,0))
        self.assertEqual(result["messages"],old[:2]+new)
        self.assertFalse(result["history_gap"]);self.assertEqual(result["current_view_start"],2)
        self.assertFalse(customer_text_ready(result))
        self.assertIsNone(join_older([o("old"),c("A"),image],[c("A"),image,c("C")]))

    def test_handled_anchor_ignores_historical_media_but_preserves_new_media(self):
        from phoneflow.assistant.wechat_reply import customer_text_ready
        c=lambda text:{"speaker":"customer","text":text}
        o=lambda text:{"speaker":"operator","text":text}
        file={"speaker":"operator","type":"file","text":None}
        image={"speaker":"customer","type":"image","text":None}
        before={"messages":[file,c("A"),o("B")],"unclassified_lines":0}
        after={"messages":[file,c("A"),o("B"),image,c("C")],"unclassified_lines":0}
        self.assertEqual(inbox.new_after_handled(before,after),3)
        self.assertEqual(inbox.visible_customer_turn(after),3)
        self.assertFalse(customer_text_ready(after))
        self.assertIsNone(inbox.new_after_handled({"messages":[c("A"),image]},after))
        twice={"messages":[c("A"),o("B"),c("A"),o("B"),image]}
        self.assertIsNone(inbox.new_after_handled(before,twice))
        repeated={"messages":[c("same"),c("same")]}
        self.assertIsNone(inbox.new_after_handled(repeated,{"messages":[c("same"),c("same"),c("new")]}))

    def test_actual_customer_adapter_markers_before_any_write(self):
        from types import SimpleNamespace
        from phoneflow.runner import RecoverableLayout,Runner
        from phoneflow.device.commands import Control
        with TemporaryDirectory() as tmp:
            work=Path(tmp);inbox.save_scope(work,"device","main",["test"])
            settings={"search_mode":"windows_ocr"}
            ctx=SimpleNamespace(output_dir=work/"outputs"/"run")
            runner=object.__new__(Runner);runner.control=Control();runner.recover_screen=Mock(return_value=True)
            with patch("phoneflow.adapters.wechat_inbox_visual.scan",side_effect=[LayoutUnavailable(),({"test":(1,"pending")},1,False,False)]):
                result=runner.invoke({"action":"wechat.inbox_scan"},inbox.action(None,None,settings,"device"),ctx,{"account":"main"})
            self.assertEqual(result["count"],1)
            self.assertEqual(len(inbox.pending(work,"device","main",["test"])),1)
            data={"messages":[{"speaker":"customer","text":"test"}],"unclassified_lines":0}
            with patch("phoneflow.adapters.wechat_context_visual.read",side_effect=[LayoutUnavailable(),data]):
                result=runner.invoke({"action":"wechat.inbox_context"},inbox.context_action(None,None,settings,"device"),ctx,{"account":"main","target":"test"})
            self.assertEqual(result["count"],1)
            self.assertEqual(inbox.get_context(work,"device","main","test")["messages"],data["messages"])
            self.assertEqual(runner.control.metrics["screen_resume_completed"],2)

    def test_exact_scope_and_explicit_badges(self):
        tree = page(("客户一", "2条未读消息", "单聊"), ("客户二", "dot", "联系人"),
                    ("客户三", None, "单聊"), ("隔壁客户一", "5条未读消息", "单聊"))
        rows, _ = inbox.scan_page(tree, {"客户一", "客户二", "客户三"})
        self.assertEqual(rows, {"客户一": [(True, 2, True)], "客户二": [(True, None, True)],
                                "客户三": [(False, None, True)]})

    def test_unknown_layout_is_not_empty(self):
        for tree in (page(("客户", "dot", "单聊"), tabs=False),
                     page(("客户", "dot", "单聊"), missing_title=True),
                     ET.fromstring('<hierarchy><node bounds="[0,0][0,0]" /></hierarchy>')):
            with self.subTest(tree=tree), self.assertRaises(LayoutUnavailable):
                inbox.scan_page(tree, {"客户"})

    def test_persistence_after_badge_clears_and_isolation(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            inbox.save_scope(work, "device-a", "main", ["批准的客户"])
            inbox.mark(work, "device-a", "main", {"批准的客户": (2, "pending")})
            inbox.mark(work, "device-a", "main", {})
            self.assertEqual(inbox.scope(work, "device-a", "main"), ("批准的客户",))
            self.assertEqual(inbox.pending(work, "device-a", "main", {"批准的客户"})[0]["count"], 2)
            self.assertEqual(inbox.pending(work, "device-b", "main", {"批准的客户"}), [])
            self.assertEqual(inbox.pending(work, "device-a", "clone", {"批准的客户"}), [])
            self.assertEqual(inbox.pending(work, "device-a", "main", {"别的客户"}), [])

    def test_workflow_runs_end_to_end_without_opening_or_saving_chat_body(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            inbox.save_scope(work, "device", "main", ["客户一", "客户二", "同名客户"])
            phone = FakePhone(page(("客户一", "2条未读消息", "单聊"), ("同名客户", "dot", "单聊")),
                              page(("同名客户", None, "群聊"), ("客户二", "dot", "")), page())
            launched = []
            def launch(ctx, *, account):
                launched.append(account)
            action = inbox.action(phone, launch, {}, "device")
            flow = {"version": 1, "name": "wechat_inbox_scan", "params": {}, "steps": [
                {"action": "wechat.inbox_scan", "id": "unread", "args": {"account": "main"}}]}
            out = offline.execute(work, snapshot={"flow": flow, "fixture": {}},
                                  build_actions=lambda _: {"wechat.inbox_scan": action})
            self.assertEqual(out["status"], "completed")
            self.assertEqual(len(phone.moves), 2)
            self.assertEqual(launched, ["main"])
            names = inbox.scope(work, "device", "main")
            rows = {x["name"]: x["state"] for x in inbox.pending(work, "device", "main", names)}
            self.assertEqual(rows, {"客户一":"pending","同名客户":"needs_review","客户二":"needs_review"})
            with open_store(work) as store:
                outputs, = store.db.execute("SELECT output FROM steps WHERE action='wechat.inbox_scan'").fetchone()
            self.assertEqual(json.loads(outputs)["count"], 3)
            self.assertNotIn("客户", outputs)

    def test_empty_scope_and_wrong_profile_do_not_launch(self):
        from types import SimpleNamespace
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            ctx = SimpleNamespace(output_dir=work / "outputs" / "run")
            launch = lambda *a, **kw: self.fail("Unapproved launch")
            runner = inbox.action(FakePhone(), launch, {}, "device").execute
            with self.assertRaises(ValueError):
                runner(ctx, account="main")
            inbox.save_scope(work, "device", "clone", ["客户"])
            with self.assertRaises(ValueError):
                runner(ctx, account="clone")


    def test_console_starts_exact_device_scan_and_reads_its_result(self):
        import time
        from console_device import fixture_phone
        from phoneflow.console import wechat_inbox as console
        from phoneflow.console.catalog import RequestError
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            app, registry = fixture_phone(self, work)
            body = {"device":"test"}
            with self.assertRaises(RequestError):
                console.start(app, body)
            self.assertEqual(console.save(app, {**body, "names":["客户一", " 客户一 "]})["names"], ("客户一",))
            phone = FakePhone(page(("客户一", "2条未读消息", "单聊")), page(), page())
            def actions(_, __, device):
                return {"wechat.inbox_scan": inbox.action(phone, lambda *a, **kw: None, {}, device)}
            registry.side_effect = actions
            run = console.start(app, body)["run_id"]
            until = time.monotonic() + 4
            while app.busy and time.monotonic() < until:
                time.sleep(.01)
            self.assertFalse(app.busy)
            self.assertEqual(console.status(app, "test", run)["count"], 1)
            self.assertEqual(console.inbox(app, "test")["items"][0]["name"], "客户一")
            config, _ = app.devices["test"]
            with config.open("a", encoding="utf-8") as f:
                f.write('\n[apps.wechat]\nprofile="clone"\n')
            self.assertFalse(console.inbox(app, "test")["items"])
            with self.assertRaises(RequestError):
                console.status(app, "test", run)


    def test_visual_pair_requires_exact_name_and_same_row(self):
        from phoneflow.adapters.wechat_inbox_visual import page_matches
        rows = [("exact",(260,340)),("exact",(267,342)),("exact2",(260,520)),("exact extra",(260,660))]
        marks = [(120,305,155,346),(120,715,155,751)]
        result=page_matches({"exact","exact2","other"},rows,marks,1200,2600)
        self.assertEqual(result, {"exact":[(True,None,False)],"exact2":[(False,None,False)]})

    def test_visual_red_shape_is_bounded_and_not_flat_background(self):
        from phoneflow.adapters.wechat_inbox_visual import red_boxes
        w,h=1000,2000
        data=bytearray(w*h*4)
        for y in range(224,252):
            for x in range(110,138):
                if (x-124)**2+(y-238)**2 < 14**2:
                    i=(y*w+x)*4
                    data[i:i+4]=bytes((18,20,235,255))
        self.assertEqual(red_boxes(w,h,data,(.08,.10,.17,.15)),[(111,225,137,251)])
        self.assertEqual(red_boxes(w,h,data,(.12,.10,.17,.15)),[])

    def test_numbered_wireless_alias_requires_exact_device_serial(self):
        from phoneflow.device.android import verified_endpoint
        from phoneflow.device.commands import DeviceOffline
        service="adb-fake123-Key2"
        alias=service+" (2)._adb-tls-connect._tcp"
        listed=(alias+" device\n").encode()
        calls=[]
        def serial(name):
            calls.append(name)
            return b"fake123\n"
        self.assertEqual(verified_endpoint(service,b"",listed,serial),alias)
        self.assertEqual(calls,[alias])
        with self.assertRaises(DeviceOffline):
            verified_endpoint(service,b"",listed,lambda name:b"wrong")
        another=(service+" (3)._adb-tls-connect._tcp device\n").encode()
        with self.assertRaises(DeviceOffline):
            verified_endpoint(service,b"",listed+another,serial)


    def test_visual_history_stitches_only_unique_overlap_preserving_repeats(self):
        from phoneflow.adapters.wechat_context_visual import collect_history,join_older
        def c(text):return {"speaker":"customer","text":text}
        def o(text):return {"speaker":"operator","text":text}
        recent=[c("同一句"),c("补充"),c("补充"),c("最终数量")]
        older=[o("上轮回复"),c("最初需求"),c("同一句"),c("补充")]
        seen=[]
        def fetch():seen.append(1);return older,0
        result=collect_history(recent,0,fetch)
        self.assertEqual(result["messages"],older[:2]+recent)
        self.assertEqual(result["current_view_start"],2)
        self.assertEqual(result["context_screens"],2);self.assertFalse(result["history_gap"])
        self.assertEqual(seen,[1]);self.assertEqual(result["unread_boundary"],"unknown")
        self.assertIsNone(join_older([c("甲"),c("乙"),c("甲"),c("乙")],[c("甲"),c("乙"),c("甲"),c("乙"),c("丙")]))
        self.assertIsNone(join_older([o("前文"),c("同一句"),c("同一句")],[c("同一句"),c("同一句"),c("之后")]))
        broken=collect_history(recent,0,lambda:([c("不重叠")],0))
        self.assertEqual(broken["messages"],recent);self.assertTrue(broken["history_gap"])
        result=collect_history([o("已回复"),c("当前问题")],0,lambda:self.fail("有前文就不翻页"))
        self.assertEqual(result["context_screens"],1)

    def test_history_is_bounded_and_never_discards_newest_view(self):
        from phoneflow.adapters.wechat_context_visual import collect_history
        c=lambda n:{"speaker":"customer","text":str(n)}
        pages=iter([([c(i) for i in range(5,12)],0),([c(i) for i in range(0,7)],0)])
        recent=[c(i) for i in range(10,17)]
        result=collect_history(recent,0,lambda:next(pages),limit=12)
        self.assertEqual(result["messages"],[c(i) for i in range(5,17)])
        self.assertEqual(result["current_view_start"],5);self.assertEqual(result["context_screens"],2)
        self.assertTrue(result["history_gap"])

    @patch.dict("sys.modules",{"phoneflow.device.windows_ocr":Mock()})
    def test_visual_older_page_title_loss_preserves_initial_without_further_input(self):
        from types import SimpleNamespace
        from unittest.mock import Mock,patch
        from phoneflow.adapters import wechat_context_visual as visual
        phone=Mock();phone.focused_component.return_value=(b"0",b"com.tencent.mm.ui.chatting.ChattingUI");phone.capture.side_effect=[b"initial",b"other"]
        ctx=SimpleNamespace(control=SimpleNamespace(remaining=lambda:30))
        latest=[{"speaker":"customer","text":"本轮问题"}]
        with patch("phoneflow.device.windows_ocr.pixels",return_value=(800,1600,b"fake")),patch("phoneflow.device.windows_ocr.locations",return_value=[]),patch.object(visual,"title_matches",side_effect=[True,False,False]),patch.object(visual,"extract",return_value=(latest,0)):
            result=visual.read(phone,ctx,Mock(),"main","测试")
        self.assertEqual(result["messages"],latest);self.assertTrue(result["history_gap"])
        self.assertEqual(phone.swipe.call_count,1);phone.key.assert_not_called()

    @patch.dict("sys.modules",{"phoneflow.device.windows_ocr":Mock()})
    def test_visual_older_restore_failure_keeps_merged_history(self):
        from types import SimpleNamespace
        from unittest.mock import Mock,patch
        from phoneflow.device.commands import CommandTimeout
        from phoneflow.adapters import wechat_context_visual as visual
        phone=Mock();phone.focused_component.return_value=(b"0",b"com.tencent.mm.ui.chatting.ChattingUI");phone.capture.side_effect=[b"initial",b"older"];phone.swipe.side_effect=[None,CommandTimeout()]
        ctx=SimpleNamespace(control=SimpleNamespace(remaining=lambda:30))
        c=lambda text:{"speaker":"customer","text":text}
        recent=[c("甲"),c("乙"),c("丙")];older=[{"speaker":"operator","text":"答复"},c("甲"),c("乙")]
        with patch("phoneflow.device.windows_ocr.pixels",return_value=(800,1600,b"fake")),patch("phoneflow.device.windows_ocr.locations",return_value=[]),patch.object(visual,"title_matches",return_value=True),patch.object(visual,"extract",side_effect=[(recent,0),(older,0)]):
            result=visual.read(phone,ctx,Mock(),"main","测试")
        self.assertEqual(result["messages"],older[:1]+recent);self.assertEqual(phone.swipe.call_count,2);phone.key.assert_not_called()

    def test_visual_bubble_rows_and_repeated_text(self):
        from phoneflow.adapters.wechat_context_visual import extract
        w,h=800,1600
        data=bytearray(bytes((17,17,17,255))*(w*h))
        for start,end in ((510,575),(625,690)):
            for y in range(start,end):
                for x in range(138,405):
                    pos=4*(y*w+x)
                    data[pos:pos+4]=bytes((44,44,44,255))
        rows,missed=extract(w,h,[("同一条",(260,540)),("同一条",(260,659)),("系统",(400,730))],data)
        self.assertEqual(rows,[{"speaker":"customer","text":"同一条"},{"speaker":"customer","text":"同一条"}])
        self.assertEqual(missed,0)

    def test_visual_empty_bubble_keeps_unknown_content_in_order(self):
        from phoneflow.adapters.wechat_context_visual import extract,join_older
        w,h=400,800
        data=bytearray(bytes((17,17,17,255))*(w*h))
        for start,end in ((250,285),(315,350),(380,410)):
            for y in range(start,end):
                for x in range(69,200):
                    pos=4*(y*w+x);data[pos:pos+4]=bytes((44,44,44,255))
        rows,missed=extract(w,h,[("先看一下",(130,265)),("再确认",(130,395))],data)
        self.assertEqual(rows,[{"speaker":"customer","text":"先看一下"},
                               {"speaker":"customer","type":"unreadable","text":None},
                               {"speaker":"customer","text":"再确认"}])
        self.assertEqual(missed,1)
        self.assertIsNone(join_older([{"speaker":"operator","text":"前文"}]+rows[:2],rows))

    def test_visual_media_cards_never_pass_thumbnail_ocr_as_customer_text(self):
        from phoneflow.adapters.wechat_context_visual import extract
        w,h=400,800
        data=bytearray(bytes((17,17,17,255))*(w*h))
        def box(l,t,r,b,color):
            raw=bytes((*color,255))*(r-l)
            for y in range(t,b):
                i=4*(y*w+l);data[i:i+len(raw)]=raw
        # File card contains a filename and download status; image thumbnails
        # contain printed words which must not become chat messages.
        box(12,110,52,150,(80,110,140));box(63,110,308,200,(44,44,44))
        box(348,245,388,285,(100,120,140));box(190,245,337,365,(230,230,230))
        box(12,465,52,505,(80,110,140));box(63,465,158,505,(44,44,44))
        box(12,525,52,565,(80,110,140));box(63,525,217,675,(148,100,160))
        lines=[("附件.xlsx",(130,135)),("37KB未下载",(130,175)),
               ("截图内的旧字",(260,290)),("改成12件",(110,482)),("图片里的字",(150,610))]
        rows,missed=extract(w,h,lines,data)
        self.assertEqual(rows,[{"speaker":"customer","type":"file","text":None,"filename":"附件.xlsx"},
                               {"speaker":"operator","type":"image","text":None},
                               {"speaker":"customer","text":"改成12件"},
                               {"speaker":"customer","type":"image","text":None}])
        self.assertEqual(missed,0)
        record={"messages":rows,"unclassified_lines":0}
        self.assertEqual(inbox.visible_customer_turn(record),2)
        self.assertIsNone(inbox.new_after_handled(record,record))

    def test_context_revision_and_old_draft_preserved(self):
        from phoneflow.adapters.wechat_inbox import store_context,get_context,save_draft
        with TemporaryDirectory() as tmp:
            work=Path(tmp)
            inbox.save_scope(work,"device","main",["customer"])
            first=store_context(work,"device","main","customer",{"messages":[{"text":"1"}]})
            save_draft(work,"device","main","customer",first,"old draft")
            second=store_context(work,"device","main","customer",{"messages":[{"text":"2"}]})
            self.assertNotEqual(first,second)
            self.assertEqual(get_context(work,"device","main","customer")["draft"],"old draft")
            self.assertTrue(get_context(work,"device","main","customer")["draft_stale"])
            with self.assertRaises(LookupError):
                save_draft(work,"device","main","customer",first,"stale write")
            self.assertIsNone(get_context(work,"wrong","main","customer"))


    @patch.dict("sys.modules",{"phoneflow.device.windows_ocr":Mock()})
    def test_scan_retries_only_initial_read_and_preserves_known_viewports(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from phoneflow.adapters import wechat_inbox_visual as visual
        w,h=640,1280
        labels=[("微信",(80,1250)),("通讯录",(240,1250)),("发现",(400,1250))]
        phone=Mock();phone.capture.return_value=b"screen";ctx=SimpleNamespace(control=SimpleNamespace(remaining=lambda:20))
        state=(b"screen",w,h,b"pixels")
        with patch("phoneflow.device.windows_ocr.locations",return_value=labels),patch("phoneflow.device.windows_ocr.pixels",return_value=(w,h,b"pixels")),patch.object(visual,"recover_list",side_effect=[LayoutUnavailable(),state,LayoutUnavailable()]),patch.object(visual,"red_boxes",return_value=[]),patch.object(visual,"page_matches",return_value={"A":[(True,None,False)]}):
            found,pages,partial,jumped=visual.scan(phone,ctx,Mock(),"main",{"A","B"})
        self.assertEqual(found,{"A":(None,"needs_review")})
        self.assertEqual((pages,partial,jumped),(1,True,False))
        self.assertEqual(phone.swipe.call_count,1)
        self.assertEqual(phone.tap.call_count,0)

    @patch.dict("sys.modules",{"phoneflow.device.windows_ocr":Mock()})
    def test_managed_scan_ignores_unrelated_and_duplicate_rows_without_unread_cue(self):
        from types import SimpleNamespace
        from unittest.mock import Mock,patch
        from phoneflow.adapters import wechat_inbox_visual as visual
        w,h=640,1280
        labels=[("微信",(80,1250)),("通讯录",(240,1250)),("发现",(400,1250))]
        phone=Mock();phone.capture.return_value=b"screen"
        ctx=SimpleNamespace(control=SimpleNamespace(remaining=lambda:30))
        with patch("phoneflow.device.windows_ocr.locations",return_value=labels),patch("phoneflow.device.windows_ocr.pixels",return_value=(w,h,b"pixels")),patch.object(visual,"recover_list",return_value=(b"screen",w,h,b"pixels")),patch.object(visual,"button",return_value=(80,1250)),patch.object(visual,"verified_list_point",return_value=(80,1250)),patch.object(visual,"red_boxes",side_effect=lambda w,h,data,region:[(60,130,70,140)] if region[1]==.08 else []),patch.object(visual,"page_matches",return_value={"A":[(True,None,False),(False,None,False)]}):
            result=visual.scan(phone,ctx,Mock(),"main",{"A","B"},list_only=True)
        self.assertEqual(result,({},1,True,False))
        phone.swipe.assert_not_called();phone.tap.assert_not_called();phone.shell.assert_not_called()

    def test_dark_theme_active_footer_recovered_from_exact_cell_ocr(self):
        from phoneflow.adapters.wechat_inbox_visual import button
        w,h=1216,2688
        initial=[("通讯录",(459,2649)),("发现",(762,2640))]
        cells=[[("微信",(152,2644))],[("通讯录",(459,2649))],[("发现",(762,2640))],[]]
        from unittest.mock import Mock
        refine=Mock(side_effect=cells)
        self.assertEqual(button(initial,w,h,refine),(152,2644))
        self.assertEqual(refine.call_count,1)
        with self.assertRaises(LayoutUnavailable):button(initial,w,h)

    @patch.dict("sys.modules",{"phoneflow.device.windows_ocr":Mock()})
    def test_mini_program_recovery_only_on_known_menu(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from phoneflow.adapters.wechat_inbox_visual import recover_list
        from phoneflow.device.android import LayoutUnavailable
        w,h=1200,2600
        class Phone:
            def __init__(self):
                self.keys=[]
            def require_focus(self,*args,**kw):
                pass
            def key(self,k):
                self.keys.append(k)
            def guard_call(self,**kw):pass
            def keyboard_visible(self):return False
            def focused_component(self,_):return b"0",b"com.tencent.mm.ui.LauncherUI"
            def pause(self,_):
                pass
            def capture(self,*args,**kw):
                return b"second"
        ctx=SimpleNamespace(control=SimpleNamespace(remaining=lambda:9))
        phone=Phone()
        menu=[("微信",(600,2480))]
        tabs=[("微信",(150,2540)),("通讯录",(450,2540)),("发现",(750,2540))]
        with patch("phoneflow.device.windows_ocr.locations",side_effect=[menu,[],tabs]), patch(
            "phoneflow.device.windows_ocr.pixels",return_value=(w,h,b"pixels")):
            self.assertEqual(recover_list(phone,ctx,b"first",w,h,b"old")[0],b"second")
        self.assertEqual(phone.keys,["BACK"])
        full=Phone()
        with patch("phoneflow.device.windows_ocr.locations",side_effect=[[],[],[("最近使用的小程序",(300,500))],[("我的小程序",(800,1300))],tabs]),patch(
            "phoneflow.device.windows_ocr.pixels",return_value=(w,h,b"pixels")):
            self.assertEqual(recover_list(full,ctx,b"first",w,h,b"old")[0],b"second")
        self.assertEqual(full.keys,["BACK"])
        other=Phone()
        with patch("phoneflow.device.windows_ocr.locations",return_value=[("陌生页面",(600,2480))]):
            with self.assertRaises(LayoutUnavailable):
                recover_list(other,ctx,b"first",w,h,b"old")
        self.assertEqual(other.keys,[])


    def test_send_action_rechecks_context_and_exact_draft(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from phoneflow.adapters.wechat_inbox import store_context,save_draft,send_action
        from phoneflow.publishing import TargetUnavailable
        with TemporaryDirectory() as tmp:
            work=Path(tmp)
            inbox.save_scope(work,"d","main",["客户"])
            data={"messages":[{"speaker":"customer","text":"问题"}],"unclassified_lines":0}
            rev=store_context(work,"d","main","客户",data)
            save_draft(work,"d","main","客户",rev,"答复")
            calls=[]
            prepare=lambda ctx,**args: calls.append(args) or (lambda:None)
            action=send_action(None,None,{"search_mode":"windows_ocr"},"d",prepare)
            ctx=SimpleNamespace(output_dir=work/"outputs"/"test")
            with patch("phoneflow.adapters.wechat_context_visual.read",return_value=data):
                dispatch=action.execute(ctx,account="main",target="客户",revision=rev,text="答复")
                self.assertTrue(callable(dispatch))
                self.assertEqual(calls[0]["text"],"答复")
                with self.assertRaises(TargetUnavailable):
                    action.execute(ctx,account="main",target="客户",revision=rev,text="其他")
            with patch("phoneflow.adapters.wechat_context_visual.read",return_value={**data,"messages":[{"speaker":"customer","text":"新问题"}]}):
                with self.assertRaises(TargetUnavailable):
                    action.execute(ctx,account="main",target="客户",revision=rev,text="答复")
            self.assertEqual(len(calls),1)


    def test_send_rechecks_only_original_latest_view_after_history_read(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from phoneflow.publishing import TargetUnavailable
        with TemporaryDirectory() as tmp:
            work=Path(tmp);inbox.save_scope(work,"d","main",["客户"])
            messages=[{"speaker":"operator","text":"先前答复"},{"speaker":"customer","text":"补一条"},{"speaker":"customer","text":"再加一条"}]
            current={"messages":messages,"current_view_start":1,"unclassified_lines":0,"coverage":"bounded_recent"}
            rev=inbox.store_context(work,"d","main","客户",current);inbox.save_draft(work,"d","main","客户",rev,"回复")
            calls=[];action=inbox.send_action(None,None,{"search_mode":"windows_ocr"},"d",lambda ctx,**kw:calls.append(kw) or (lambda:None))
            ctx=SimpleNamespace(output_dir=work/"outputs"/"run")
            with patch("phoneflow.adapters.wechat_context_visual.read",return_value={"messages":messages[1:],"unclassified_lines":0}) as read:
                self.assertTrue(callable(action.execute(ctx,account="main",target="客户",revision=rev,text="回复")))
                self.assertEqual(read.call_args.kwargs["max_screens"],1)
            with patch("phoneflow.adapters.wechat_context_visual.read",return_value={"messages":messages[1:]+[{"speaker":"customer","text":"新消息"}],"unclassified_lines":0}):
                with self.assertRaises(TargetUnavailable):action.execute(ctx,account="main",target="客户",revision=rev,text="回复")
            self.assertEqual(len(calls),1)

    def test_console_confirmed_send_and_repeat_rejected(self):
        import time
        from unittest.mock import patch
        from console_device import fixture_phone
        from phoneflow.console import wechat_inbox as console
        from phoneflow.console.catalog import RequestError
        from phoneflow.runner import Action
        with TemporaryDirectory() as tmp:
            work=Path(tmp)
            app,registry=fixture_phone(self,work)
            body={"device":"test","name":"客户"}
            console.save(app,{"device":"test","names":["客户"]})
            _,_,device,account=console.target(app,"test")
            inbox.mark(work,device,account,{"客户":(2,"pending")})
            rev=inbox.store_context(work,device,account,"客户",{"messages":[{"text":"question"}]})
            inbox.save_draft(work,device,account,"客户",rev,"reply")
            args={**body,"revision":rev,"text":"reply"}
            calls=[]
            registry.return_value={"wechat.inbox_send":Action(lambda ctx,**a:lambda:calls.append(a),
                                                             device=True,publish=True)}
            with patch("phoneflow.ownership.enroll",return_value="scope"),patch("phoneflow.ownership.Fence.available",return_value=True):
                with self.assertRaises(RequestError):
                    console.send(app,args)
                rid=console.send(app,{**args,"confirm":True})["run_id"]
                until=time.monotonic()+5
                while app.busy and time.monotonic()<until:
                    time.sleep(.02)
                self.assertEqual(console.status(app,"test",rid)["send_state"],"submitted")
                self.assertEqual(len(calls),1)
                self.assertEqual(console.context(app,body)["context"]["send_state"],"submitted")
                with self.assertRaises(RequestError):
                    console.send(app,{**args,"confirm":True})


    def test_handled_returns_to_inbox_on_a_new_mark(self):
        with TemporaryDirectory() as tmp:
            work=Path(tmp)
            names={"客户"}
            inbox.save_scope(work,"d","main",names)
            inbox.mark(work,"d","main",{"客户":(2,"pending")})
            rev=inbox.store_context(work,"d","main","客户",{"messages":[{"text":"question"}]})
            inbox.finish(work,"d","main","客户",rev,"submitted")
            self.assertEqual(inbox.pending(work,"d","main",names),[])
            self.assertEqual(len(inbox.pending(work,"d","main",names,handled=True)),1)
            inbox.mark(work,"d","main",{"客户":(1,"pending")})
            self.assertEqual(len(inbox.pending(work,"d","main",names)),1)
            self.assertEqual(inbox.pending(work,"d","main",names,handled=True),[])


    def test_identical_new_unread_invalidates_only_the_previous_reply_epoch(self):
        from phoneflow.adapters.wechat_inbox import store_context,get_context,save_draft,finish
        with TemporaryDirectory() as tmp:
            work=Path(tmp)
            names={"客户"}
            inbox.save_scope(work,"d","main",names)
            inbox.mark(work,"d","main",{"客户":(1,"pending")})
            data={"messages":[{"speaker":"customer","text":"在吗？"}]}
            first=store_context(work,"d","main","客户",data)
            save_draft(work,"d","main","客户",first,"在")
            finish(work,"d","main","客户",first,"submitted")
            inbox.mark(work,"d","main",{"客户":(1,"pending")})
            self.assertTrue(get_context(work,"d","main","客户")["refresh_required"])
            with self.assertRaises(LookupError):
                save_draft(work,"d","main","客户",first,"old")
            inbox.mark(work,"d","main",{"客户":(1,"pending")})
            self.assertEqual(len(inbox.pending(work,"d","main",names)),1)
            second=store_context(work,"d","main","客户",data)
            self.assertNotEqual(first,second)
            self.assertTrue(get_context(work,"d","main","客户")["draft_stale"])
            self.assertEqual(store_context(work,"d","main","客户",data),second)
