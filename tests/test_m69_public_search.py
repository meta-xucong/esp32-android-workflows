"""Public search recovery through real M52 decisions and synthetic cast/radio transports."""
from contextlib import nullcontext
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import Mock,patch
from xml.etree import ElementTree as ET

from phoneflow.assistant import public_review as pub,public_search as proof
from phoneflow.device import windows_ocr
from phoneflow.device.commands import PhoneOwnerActive,PhoneCallActive,HidUncertain,StopRequested
from tests import test_m56_public as base,test_m57_public as prior,test_m67_cast as cast


RESET=("review.reset_query",{})
WAIT=("ui.wait",{})
OLD="雾中山路"
NEW="落日剪影"


def toolbar(package=base.XHS,word=OLD):
    root=ET.fromstring(base.ROOT.format("").replace(base.XHS,package))
    def add(kind,box,text,**attrs):
        return ET.SubElement(root.find("node"),"node",{"package":package,"class":"android.widget."+kind,
            "text":text,"enabled":"true","clickable":"true","bounds":box,**attrs})
    add("ImageButton","[20,95][120,240]","返回")
    add("EditText","[130,98][720,230]",word,focused="true",**{
        "showing-hint-text":"false","resource-id":"pkg:id/search_input"})
    add("ImageButton","[730,98][838,230]","",**{"content-desc":"清空"})
    add("TextView","[865,98][1040,230]","搜索")
    return root


class Fixture(TestCase):
    def setUp(self):
        b=self.b=prior.Background("test_actual_loopback_api_worker_restart_resume_no_harness")
        b.setUp()
        self.addCleanup(b.doCleanups)
        self.job=b.job
        self.s=b.s
        self.phone,self.feed,self.radio=cast.handset()
        b.p=self.phone
        self.phone.owner_state.was_human.return_value=False
        self.phone.owner_stamp=17
        self.feed.state["activity"]="pkg.SearchActivity"
        self.phone.hid.target(base.XHS)
        self.phone.layout=Mock(return_value=toolbar())
        self.phone.launch=Mock()
        b.cfg["ble_navigation"].clear()
        b.cfg["ble_navigation"].update(self.phone.hid.link)
        b.job.config=b.config
        b.job.phone=self.phone
        b.job.state.update(keyword=NEW,stage="field")
        self.path=proof.folder(b.root,"test","xhs")
        self.path.mkdir(parents=True)
        self.marker=self.path/"last-query"
        self.previous="f"*32
        self.mark()
        b.use(patch.object(cast.ble,"bound_link",side_effect=lambda link:nullcontext(self.radio)))
        b.use(patch.object(cast.Android,"adb",side_effect=AssertionError("no device shell")))
        b.use(patch.object(cast.Process,"run",side_effect=AssertionError("no external process")))

    def mark(self):
        pub.save(self.marker,dict(source=self.previous,round=1,proof=proof.receipt(self.job,OLD)))

    def recover(self,*commands):
        self.b.provider.calls=list(commands or [RESET])
        self.job.interrupt("retained_results")

    def legacy(self):
        self.marker.unlink(missing_ok=True)
        post=dict(base.POST,keyword=OLD)
        old=dict(self.s,id=self.previous,keyword=OLD,post=post,candidates=[post],status="done",
                 stage="done",completed_pages=1,total=5,
                 scope=pub.signature(self.b.cfg,self.job.link,self.job.profile,self.b.config,"xhs"))
        (self.path/"current").write_text(self.previous,"ascii")
        pub.save(self.path/(self.previous+".json"),old)
        return old

    def switch(self,fn):
        answer=self.b.provider.complete
        def complete(*args):
            result=answer(*args)
            fn()
            return result
        self.b.provider.complete=complete


    def no_cards(self,word=NEW,page=1):
        tree=toolbar(word=word)
        f=tree.find(".//node[@focused='true']")
        f.set("class","android.widget.TextView")
        f.set("focused","false")
        self.phone.layout.return_value=tree
        self.job.app=Mock(visible={})
        self.job.app.read_list.return_value=tree
        self.s.update(stage="results",result_page=page,result_pages=2,issued_round=1)
        self.b.provider.calls=[("review.more",{})]

class Product(Fixture):
    def test_ai_can_advance_when_current_list_has_no_usable_cards(self):
        self.no_cards()
        self.job.step()
        self.assertEqual(self.s["stage"],"more")
        self.assertEqual(self.s["events"][-1]["choice"],"review.more")
        self.assertFalse(self.radio.ops)
        with patch.object(self.phone.hid,"scroll_content") as scroll:
            self.job.step()
            scroll.assert_called_once_with()
        self.assertEqual((self.s["stage"],self.s["keyword"],self.s["result_page"]),("results",NEW,2))
        self.assertEqual(self.s["sent"],0)

    def test_plan_tick_old_query_to_draft_no_harness_or_resume(self):
        self.legacy()
        b=self.b
        b.opts.keyword=NEW
        b.opts.rounds=1
        b.opts.pages=1
        b.opts.drafts=1
        b.enable()
        b.provider.calls=[RESET,prior.CHOOSE,prior.DRAFT]
        original=self.phone.tap
        def tap(x,y):
            result=original(x,y)
            if (x,y)==(784,164):self.phone.layout.return_value=toolbar(word="")
            return result
        self.phone.tap=tap
        outcome=b.sch.tick(lambda _:b.provider,plan_id=b.ident)
        state=json.loads(b.path.read_text("utf8"))
        self.assertEqual(outcome["outcome"],"done",(outcome,state["events"],self.radio.ops))
        self.assertEqual((state["sent"],state["keyword"],state["drafts"][0]["status"]),(0,NEW,"local_draft"))
        self.assertEqual([r["context"]["stage"] for r in b.provider.requests],["seek","choose","draft"])
        self.assertEqual(len({r["task_id"] for r in b.provider.requests}),1)
        self.assertEqual([r["event"] for r in state["events"]].count("query_reset"),1)
        self.assertEqual([r[0] for r in self.radio.ops].count("tap"),3)
        self.assertTrue(any(op[0]=="frame" for op in self.radio.ops))
        self.assertFalse(b.sch.get(b.ident)["enabled"])

    def test_field_recovery_crop_and_reentry(self):
        self.recover()
        r=self.b.provider.requests[0]
        self.assertEqual(r["context"]["previous_query"],OLD)
        self.assertEqual(r["context"]["keyword"],NEW)
        self.assertEqual({t["id"] for t in r["available_tools"]},{"review.reset_query","ui.wait"})
        self.assertIn("image",r["last_result"][0])
        self.assertAlmostEqual(pub.vision.observe.call_args.kwargs["toolbar_bottom"],230/2400)
        self.assertEqual(self.s["stage"],"field")
        self.assertEqual(self.s["reset_round"],1)
        self.assertEqual([op[0] for op in self.radio.ops],["tap"])
        self.assertEqual(self.s["sent"],0)
        self.assertNotIn(OLD,self.job.path.read_text("utf8"))

    def test_issued_header_stores_only_scoped_proof(self):
        self.s.update(stage="results",issued_round=1)
        proof.remember(self.job,toolbar(word=NEW))
        marker=json.loads(self.marker.read_text("utf8"))
        self.assertNotIn(NEW,str(marker))
        self.assertNotIn(OLD,str(marker))
        self.assertEqual(marker["proof"],proof.receipt(self.job,NEW))
        self.assertNotIn("issued_round",self.s)
        self.s.update(keyword="新目标",id="e"*32)
        self.assertIsNone(proof.prior(self.job,OLD))
        self.assertTrue(proof.prior(self.job,NEW))

    def test_only_toolbar_is_encoded_no_generic_icons(self):
        with patch.object(windows_ocr,"pixels",return_value=(1000,2000,b"")), \
             patch.object(windows_ocr,"locations",return_value=[]), \
             patch.object(windows_ocr,"region_jpeg",return_value=b"\xff\xd8\xff\xd9") as encode:
            size,_,controls,patches=pub.vision._pixels(b"",5,toolbar_bottom=.12)
        self.assertEqual(encode.call_args.args[3],(0,80,1000,240))
        self.assertEqual((size,controls,patches),((1000,2000),(),()))

    def test_ordinary_entry_does_not_invoke_recovery(self):
        self.phone.layout.return_value=toolbar(word="")
        self.job.step()
        self.assertEqual(self.s["stage"],"results")
        self.assertEqual(self.phone.layout.call_count,1)
        pub.vision.observe.assert_not_called()
        self.assertFalse(self.b.provider.requests)


class Compatibility(Fixture):
    def test_no_cards_preserves_original_search_on_last_screen_or_old_query(self):
        for word,page in ((NEW,2),(OLD,1)):
            self.no_cards(word,page)
            with self.assertRaises(pub.LayoutUnavailable):self.job.step()
            self.assertFalse(self.radio.ops)
            self.assertEqual(self.s["stage"],"results")
        self.assertFalse(self.b.provider.requests)

    def test_worker_restarts_from_the_same_search_after_provider_loss(self):
        self.legacy()
        b=self.b
        b.opts.keyword=NEW
        b.opts.rounds=1
        b.enable()
        result=b.sch.tick(lambda _:Mock(complete=Mock(side_effect=pub.model.ModelTimeout)),plan_id=b.ident)
        self.assertEqual(result["outcome"],"device_wait")
        self.assertEqual(b.sch.get(b.ident)["runs"],0)
        self.assertIn("模型连接暂时中断",result["reason"])
        waiting=json.loads(b.path.read_text("utf8"))
        self.assertEqual((waiting["stage"],waiting["status"]),("seek","waiting"))
        self.assertFalse(self.radio.ops)
        b.now[0]+=60
        b.provider.calls=[RESET,prior.CHOOSE,prior.DRAFT]
        original=self.phone.tap
        def tap(x,y):
            result=original(x,y)
            if (x,y)==(784,164):self.phone.layout.return_value=toolbar(word="")
            return result
        self.phone.tap=tap
        worker=prior.Scheduler(b.root,clock=b.sch.clock)
        tick=worker.tick(lambda _:b.provider,plan_id=b.ident)
        self.assertEqual(tick["outcome"],"done",tick)
        done=json.loads(b.path.read_text("utf8"))
        self.assertEqual((done["id"],done["keyword"],done["sent"]),(waiting["id"],NEW,0))
        self.phone.launch.assert_called_once()

    def test_unavailable_before_or_after_model_hands_back_the_same_pending_field(self):
        for reads in ([pub.LayoutUnavailable()],[toolbar(),pub.CommandTimeout()]):
            self.phone.layout.side_effect=reads
            with self.assertRaisesRegex(pub.LinkError,"observe"):self.recover()
            self.assertEqual((self.s["stage"],self.s["keyword"]),("field",NEW))
            self.assertFalse(self.radio.ops)
        self.phone.layout.side_effect=None
        self.recover()
        self.assertEqual(len(self.radio.ops),1)

    def test_previous_cli_record_migrates_after_current_moves(self):
        self.legacy()
        self.s["previous_review"]=proof.current(self.path)
        (self.path/"current").write_text(self.s["id"],"ascii")
        self.recover()
        self.assertEqual(len(self.radio.ops),1)

    def test_wait_then_reobserve(self):
        self.recover(WAIT)
        self.assertFalse(self.radio.ops)
        self.recover()
        self.assertEqual(self.b.provider.requests[1]["context"]["previous"][0]["choice"],"ui.wait")
        self.assertEqual(self.s["attempts"],0)

    def test_different_screen_and_app(self):
        for package in (base.DY,base.XHS):
            for width,height in ((720,1600),(1080,2400),(1440,3120)):
                tree=toolbar(package)
                for n in tree.iter("node"):
                    l,t,r,b=pub.bounds(n)
                    n.set("bounds",f"[{l*width//1080},{t*height//2400}][{r*width//1080},{b*height//2400}]")
                self.phone.hid.target(package)
                with patch.object(self.phone.hid,"display",return_value=base.Display(width,height,410,902,26)):
                    controls=pub.hid_navigation.query_controls(self.phone,tree,package)
                    self.assertEqual(controls.word,OLD)
                    self.assertLess(abs(controls.point[0]-784*width/1080),2)
                    self.assertLess(abs(controls.point[1]-164*height/2400),2)

    def test_touch_and_call_while_model_decides(self):
        for key,error in (("human",PhoneOwnerActive),("call",PhoneCallActive)):
            with self.subTest(key=key):
                answer=self.b.provider.complete
                self.switch(lambda:self.feed.state.update({key:True}))
                with self.assertRaises(error):self.recover()
                self.feed.state[key]=False
                self.phone.state(fresh=True)
                self.b.provider.complete=answer
        self.assertFalse(self.radio.ops)

    def test_lost_response_no_claimed_reset(self):
        self.b.provider.complete=Mock(side_effect=pub.model.ModelTimeout)
        with self.assertRaises(pub.model.ModelTimeout):self.recover()
        self.assertNotIn("reset_round",self.s)
        self.assertFalse(self.radio.ops)

    def test_no_press_when_live_row_moves_then_replan(self):
        control=self.phone.layout.return_value.find("node")[2]
        self.switch(lambda:control.set("bounds","[739,98][849,230]"))
        self.recover()
        self.assertFalse(self.radio.ops)
        self.assertEqual(self.s["events"][-1]["event"],"query_changed")
        self.recover()
        self.assertEqual(len(self.radio.ops),1)

    def test_known_previous_round_only(self):
        self.s["id"]=self.previous
        self.assertFalse(proof.prior(self.job,OLD))
        self.s["round"]=2
        self.assertTrue(proof.prior(self.job,OLD))


class Counterexamples(Fixture):
    def test_no_usable_cards_same_activity_keyword_changed_while_ai_thinks(self):
        self.no_cards()
        self.switch(lambda:setattr(self.phone.layout,"return_value",toolbar(word=OLD)))
        with self.assertRaisesRegex(pub.LinkError,"scene_changed"):self.job.step()
        self.assertEqual(self.s["stage"],"results")
        self.assertFalse(self.radio.ops)

    def test_unowned_text_and_unknown_ime_get_no_image(self):
        protected=toolbar()
        protected.find("node")[1].set("password","true")
        with self.assertRaisesRegex(pub.LinkError,"protected_screen"):self.job.query_proposal(protected)
        for field,value in (("text","用户自己写的字"),("showing-hint-text","true"),
                            ("focused","false"),("showing-hint-text",""),("enabled","false")):
            tree=toolbar()
            tree.find("node")[1].set(field,value)
            self.assertFalse(self.job.query_proposal(tree))
        for ime in (-1,1700):
            self.feed.state["ime_top"]=ime
            self.phone.state(fresh=True)
            self.assertFalse(self.job.query_proposal(toolbar()))
        pub.vision.observe.assert_not_called()
        self.assertFalse(self.radio.ops)

    def test_wrong_scope_and_swapped_device(self):
        self.assertTrue(proof.prior(self.job,OLD))
        self.b.cfg["_binding"]["device_id"]="other"
        self.assertFalse(proof.prior(self.job,OLD))
        self.b.cfg["_binding"]["device_id"]="test"
        self.job.profile["profile_revision"]+=1
        self.assertFalse(proof.prior(self.job,OLD))
        self.job.profile["profile_revision"]-=1
        self.job.platform="douyin"
        self.assertFalse(proof.prior(self.job,OLD))

    def test_multiple_fields_or_controls_and_interactions(self):
        for i in (1,2,3):
            tree=toolbar()
            tree.find("node").append(deepcopy(tree.find("node")[i]))
            self.assertFalse(self.job.query_proposal(tree))
        tree=toolbar()
        tree.find("node")[2].set("content-desc","清空记录")
        with self.assertRaisesRegex(pub.LinkError,"protected_screen"):self.job.query_proposal(tree)
        for word in ("清空历史记录","全部删除","发送","分享","确认"):
            tree=toolbar()
            tree.find("node")[2].set("content-desc",word)
            self.assertFalse(self.job.query_proposal(tree))
        tree=toolbar()
        ET.SubElement(tree.find("node"),"node",package=base.XHS,text="关注",bounds="[725,97][840,231]")
        self.assertFalse(self.job.query_proposal(tree))
        for i,k,v in ((2,"class","android.widget.RadioButton"),(2,"bounds","[-20,98][838,230]"),
                      (3,"content-desc","发布"),(2,"text","删除")):
            tree=toolbar()
            tree.find("node")[i].set(k,v)
            self.assertFalse(self.job.query_proposal(tree))

    def test_untrusted_model_cannot_supply_tap_or_send(self):
        with self.assertRaisesRegex(pub.LinkError,"invalid_decision"):
            self.recover(("ui.tap",{"x":886,"y":119}),("review.reset_query",{"send":True}))
        self.assertFalse(self.radio.ops)

    def test_unconfirmed_or_foreign_legacy_never_confers_permission(self):
        valid=self.legacy()
        for k,v in (("flight","tap"),("status","paused"),("platform","douyin"),("device","wrong"),
                    ("scope","invalid"),("candidates",[]),("events",[dict(event="reuse_matching_results")])):
            pub.save(self.path/(self.previous+".json"),dict(valid,**{k:v}))
            self.assertFalse(proof.prior(self.job,OLD))
        pub.save(self.path/(self.previous+".json"),valid)
        for bad in ("not json","[]","null","{}",'{"source":false}'):
            self.marker.write_text(bad,"utf8")
            self.assertFalse(proof.prior(self.job,OLD))

    def test_proposal_not_valid_after_edit_or_new_receipt(self):
        for change in (lambda:self.phone.layout.return_value.find("node")[1].set("text","有人接手了"),
                       lambda:self.marker.write_text("{}","utf8")):
            answer=self.b.provider.complete
            self.phone.layout.return_value=toolbar()
            self.switch(change)
            self.recover()
            self.b.provider.complete=answer
        self.assertFalse(self.radio.ops)

    def test_submission_pending_and_selected_work_cannot_clear(self):
        for key,value in (("stage","submit"),("post",base.POST),("flight","tap"),("issued_round",1),
                          ("reset_round",1),("candidates",[base.POST]),("keyword",OLD)):
            with patch.dict(self.s,{key:value}):
                self.assertFalse(self.job.query_proposal(toolbar()))
        self.assertFalse(self.b.provider.requests)

    def test_never_press_twice_or_replay_uncertain(self):
        self.recover()
        with self.assertRaisesRegex(pub.LinkError,"existing_editor"):self.recover()
        self.assertEqual(len(self.radio.ops),1)
        self.s.pop("reset_round")
        def lost(*pos):
            pub.Issue(self.job).reserve("tap")
            raise HidUncertain
        self.phone.tap=lost
        with self.assertRaises(HidUncertain):self.recover()
        with self.assertRaisesRegex(pub.LinkError,"hid_unknown"):self.job.run()
        self.assertEqual(json.loads(self.job.path.read_text("utf8"))["flight"],"tap")

    def test_cancelled_while_awaiting_model(self):
        self.switch(self.job.stop.set)
        with self.assertRaises((StopRequested,pub.orchestrator.Stopped)):self.recover()
        self.assertFalse(self.radio.ops)
