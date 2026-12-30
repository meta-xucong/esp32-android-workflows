"""Real scheduler and HID pipeline with synthetic cast windows and no physical transport."""
import json
from unittest.mock import patch
from xml.etree import ElementTree as ET

from tests import test_m69_public_search as setup, test_m56_public as base, test_m57_public as plan
from phoneflow.assistant import public_review as pub, public_obstacles as obstacles
from phoneflow.device.cast import CastPhone,APPS
from phoneflow.device.commands import PhoneOwnerActive,PhoneCallActive,HidUncertain,StopRequested

observe_frame=pub.vision.observe


def decide(action,kind="drawn"):
    return "ui.obstacle",dict(kind=kind,action=action)


def sheet():
    t=base.scene("哔啵","在这个画面按任意地方","看看别的")
    t.find("node").attrib.update({"class":"vendor.widget.Dialog","bounds":"[180,470][923,1770]"})
    return t


class Case(setup.Fixture):
    def setUp(self):
        super().setUp()
        self.s.update(stage="results",actions=1)
        self.phone.hid.display()
        self.frame=pub.replace(self.b.frame,scope=(b"0",b"pkg.SearchActivity",17),
                               controls=(("icon-1",(432,802)),),patches=(bytes(81),),sample=bytes(384))
        pub.vision.observe.return_value=self.frame
        self.phone.layout.return_value=sheet()
        self.window=dict(app=base.XHS,activity="pkg.SearchActivity",base=4,front=7,generation=44)
    def system(self):
        self.feed.state.update(activity="",package="",dialog_scope=1,permission_window=self.window)
        self.phone._last=None
    def flow(self,*calls,tree=None):
        self.b.provider.calls=list(calls)
        self.job.interrupt("LayoutUnavailable",tree=tree)
    def request(self,*calls):
        self.b.provider.calls=list(calls)
        return obstacles.permission(self.job)
    def background(self,*calls):
        b=self.b
        b.opts.keyword=setup.NEW
        b.opts.rounds=1
        b.opts.pages=1
        b.opts.drafts=1
        b.enable()
        b.provider.calls=list(calls)
        result=b.sch.tick(lambda _:b.provider,plan_id=b.ident)
        state=json.loads(b.path.read_text("utf8"))
        self.assertEqual(result["outcome"],"done",(result,state["events"],self.radio.ops))
        self.assertEqual((state["sent"],state["drafts"][0]["status"]),(0,"local_draft"))
        self.assertEqual(b.sch.get(b.ident)["sent_attempts"],0)
        self.assertEqual(len({r["task_id"] for r in b.provider.requests}),1)
        self.assertFalse(b.provider.calls)
        return state


class Product(Case):
    def test_original_comments_may_be_the_layer_itself(self):
        self.s.update(stage="read",post=base.POST,detail_scope=self.job.identity(),pages=2)
        panel=sheet()
        panel.find("node")[0].set("text","小黄")
        panel.find("node")[1].set("text","下雨天怎么拍")
        self.flow(("review.read",{"rows":'[[1,2,0,0,""]]'}),tree=panel)
        self.assertEqual(self.s["stage"],"scroll")
        self.assertEqual(self.s["comments"][0]["text"],"下雨天怎么拍")
        self.assertFalse(self.radio.ops)
        offered={t["id"] for t in self.b.provider.requests[0]["available_tools"]}
        self.assertEqual(offered,{"ui.obstacle","review.read","ui.wait"})
        self.flow(("ui.scroll",{}),tree=panel)
        self.assertEqual([x[0] for x in self.radio.ops],["point","wheel"])
        self.assertEqual((self.s["page"],self.s["stage"]),(2,"read"))

    def test_only_unpressed_search_resumes_without_retyping(self):
        self.s["stage"]="field"
        self.phone.layout.return_value=setup.toolbar(word="")
        self.b.provider.calls=[decide("escape","request")]
        def block(name):
            self.assertEqual(name,"ENTER")
            self.system()
            raise pub.hid.HidUnavailable("foreground_changed")
        with patch.object(self.phone,"key",block):
            self.job.guarded_step()
        self.assertEqual(self.s["stage"],"submit")
        self.feed.state.update(activity="pkg.SearchActivity",package=base.XHS)
        self.feed.state.pop("permission_window")
        self.phone._last=None
        self.phone.layout.return_value=setup.toolbar(word=setup.NEW)
        self.job.guarded_step()
        self.assertEqual(self.s["stage"],"results")
        self.assertEqual(self.radio.ops[-1][0],"tap")
        self.assertEqual(self.radio.ops[-2],["key","ESCAPE"])
        self.assertNotIn("unpressed_query",self.s)
        self.assertFalse(any("ENTER" in op for op in self.radio.ops))

    def test_worker_modal_during_read_to_same_local_draft(self):
        self.phone.layout.return_value=setup.toolbar(word="")
        adapter=pub.APPS["xhs"]
        original=adapter.read_panel
        seen=[]
        def panel(app):
            seen.append(True)
            return sheet() if len(seen)==1 else original(app)
        with patch.object(adapter,"read_panel",panel):
            s=self.background(plan.CHOOSE,decide("escape","notice"),plan.DRAFT)
        self.assertEqual([e["stage"] for e in s["events"] if e["event"]=="dismiss_issued"],["read"])
        self.assertEqual(self.radio.ops.count(["key","ESCAPE"]),1)
        self.assertEqual(self.b.read,["a"])
        self.assertEqual(len(seen),2)

    def test_worker_permission_after_launch_no_retyping_or_other_app(self):
        self.phone.layout.return_value=setup.toolbar(word="")
        step=pub.Review.step
        placed=[]
        def interrupt(job):
            if job.state["stage"]=="results" and not placed:
                placed.append(True)
                self.system()
            return step(job)
        original=self.phone.hid.dismiss_request
        def escape(proof):
            result=original(proof)
            self.feed.state.update(activity="pkg.SearchActivity",package=base.XHS)
            self.feed.state.pop("permission_window")
            return result
        with patch.object(self.phone.hid,"dismiss_request",escape),patch.object(pub.Review,"step",interrupt):
            s=self.background(decide("escape","request"),plan.CHOOSE,plan.DRAFT)
        self.assertTrue(placed)
        self.assertEqual(self.radio.ops.count(["key","ESCAPE"]),1)
        self.assertEqual(s["keyword"],setup.NEW)
        self.assertFalse(any("PNG" in c for c in self.feed.calls))
        r=self.b.provider.requests[0]
        self.assertEqual(r["context"]["surface"],"system_request")
        self.assertNotIn("pkg.SearchActivity",str(r))
        self.assertNotIn("image",str(r))

    def test_ad_can_expire_or_be_dismissed_without_publishing(self):
        self.flow(decide("wait","ad"))
        self.assertFalse(self.radio.ops)
        self.flow(decide("icon-1","ad"))
        self.assertEqual([r[0] for r in self.radio.ops],["tap"])
        self.assertEqual((self.s["stage"],self.s["sent"]),("results",0))
        self.assertNotIn("base64",self.job.path.read_text("utf8"))
        r=self.b.provider.requests[-1]
        self.assertEqual(r["context"]["previous"][0]["action"],"wait")
        self.assertEqual({t["id"] for t in r["available_tools"]},{"ui.obstacle","ui.wait"})

    def test_opaque_canvas_without_ocr_or_semantics(self):
        self.flow(decide("escape"),tree=ET.fromstring("<hierarchy/>"))
        self.assertEqual(self.radio.ops,[["key","ESCAPE"]])
        self.assertIn("image",self.b.provider.requests[0]["last_result"][0])

    def test_in_band_layer_stops_business_read_no_extra_screenshot(self):
        self.feed.panel=ET.tostring(sheet())
        self.phone.public_read=True
        with self.assertRaises(pub.hid.DialogInterrupted):CastPhone.layout(self.phone)
        self.assertEqual(sum(c.startswith("TREE") for c in self.feed.calls),1)
        self.assertFalse(any("PNG" in c for c in self.feed.calls))
        self.assertFalse(self.radio.ops)


class Compatibility(Case):
    def test_replaced_comments_before_scroll_do_not_advance(self):
        self.s.update(stage="scroll",post=base.POST,detail_scope=self.job.identity(),
                      comments=[dict(post_ref="p")],pages=2)
        pub.vision.observe.side_effect=[self.frame,pub.replace(self.frame,sample=bytes([122])*384)]
        self.flow(("ui.scroll",{}))
        self.assertFalse(self.radio.ops)
        self.assertEqual((self.s["page"],self.s["stage"]),(1,"scroll"))

    def test_pixel_timeout_yields_instead_of_dispatching_a_key(self):
        with patch.object(pub.vision,"_pixels",side_effect=TimeoutError),self.assertRaisesRegex(pub.LinkError,"observe"):
            observe_frame(self.phone,"xhs")
        self.assertFalse(self.radio.ops)
        self.assertFalse(self.b.provider.requests)

    def test_no_window_support_on_legacy_projection(self):
        self.system()
        self.feed.state.pop("dialog_scope")
        self.assertFalse(self.request())
        self.assertIsNone(self.phone.foreground())
        self.assertFalse(self.radio.ops)
        self.assertFalse(self.b.provider.requests)

    def test_second_app_and_rotated_screen(self):
        self.system()
        self.feed.state.update(width=2400,height=1080,rotation=1)
        self.window["app"]=APPS[1]
        self.job.package=APPS[1]
        self.phone.hid.target(APPS[1])
        self.assertTrue(self.request(decide("escape","request")))
        self.assertEqual(self.radio.ops,[["key","ESCAPE"]])

    def test_same_app_second_window_without_dialog_name(self):
        self.feed.state.update(dialog_scope=1,app_layer=True)
        self.phone._last=None
        self.phone.public_read=True
        self.feed.panel=ET.tostring(base.scene("普通页面"))
        with self.assertRaises(pub.hid.DialogInterrupted):CastPhone.layout(self.phone)
        self.phone.public_read=False
        self.assertIsNotNone(CastPhone.layout(self.phone))

    def test_wait_does_not_drop_selected_work(self):
        self.system()
        self.s.update(post=base.POST,stage="scroll",comments=[{"id":"seen"}],page=2)
        self.assertTrue(self.request(decide("wait","request")))
        self.assertTrue(self.request(decide("escape","request")))
        self.assertEqual((self.s["page"],self.s["comments"],self.s["post"]),(2,[{"id":"seen"}],base.POST))
        self.assertEqual(self.radio.ops,[["key","ESCAPE"]])

    def test_countdown_disappears_before_escape_or_click(self):
        for action in ("escape","icon-1"):
            pub.vision.observe.side_effect=[self.frame,pub.replace(self.frame,sample=bytes([240])*384)]
            self.flow(decide(action,"ad"))
            self.assertEqual(self.s["events"][-1]["event"],"obstacle_changed")
        self.assertFalse(self.radio.ops)

    def test_scope_changed_during_permission_decision(self):
        self.system()
        self.switch(lambda:self.window.update(generation=45))
        self.assertTrue(self.request(decide("escape","request")))
        self.assertFalse(self.radio.ops)
        self.assertEqual(self.s["events"][-1]["event"],"obstacle_changed")

    def test_owner_call_stop_preempt_pending_key(self):
        for key,error in (("call",PhoneCallActive),("human",PhoneOwnerActive)):
            self.system()
            with patch.dict(self.feed.state,{key:True}),self.assertRaises(error):
                self.request()
        self.system()
        self.switch(self.job.stop.set)
        with self.assertRaises((StopRequested,pub.orchestrator.Stopped)):self.request(decide("escape","request"))
        self.assertFalse(self.radio.ops)


class Counterexamples(Case):
    def test_cannot_scroll_on_wrong_post_or_out_of_budget(self):
        self.s.update(stage="scroll",post=base.POST,detail_scope=self.job.identity(),pages=2)
        for ref,page in (("other",1),("p",2)):
            self.s.update(comments=[dict(post_ref=ref)],page=page)
            with self.assertRaisesRegex(pub.LinkError,"invalid_decision"):
                self.flow(("ui.scroll",{}),("review.end",{}))
        self.assertFalse(self.radio.ops)

    def test_no_submission_on_other_draft_changed_search_or_uncertain_press(self):
        self.s.update(stage="submit")
        self.phone.layout.return_value=setup.toolbar(word=setup.NEW)
        with self.assertRaisesRegex(pub.LinkError,"search_submission_interrupted"):
            self.job.guarded_step()
        self.s["unpressed_query"]=pub.digest([self.s["id"],1,setup.NEW,17,0])
        for attr,val in (("text","发送"),("content-desc","开通")):
            self.phone.layout.return_value=setup.toolbar(word=setup.NEW)
            self.phone.layout.return_value.find("node")[-1].set(attr,val)
            with self.assertRaisesRegex(pub.LinkError,"search_submission_interrupted"):
                self.job.guarded_step()
        self.phone.layout.return_value=setup.toolbar(word="另一个人的输入")
        with self.assertRaisesRegex(pub.LinkError,"search_submission_interrupted"):
            self.job.guarded_step()
        self.assertFalse(self.radio.ops)

    def test_permission_is_not_a_target_or_screen_grant(self):
        self.system()
        with self.assertRaises(pub.LayoutUnavailable):self.phone.capture(base.XHS)
        with self.assertRaises(pub.hid.HidUnavailable):self.phone.tap(44,88)
        self.assertFalse(self.radio.ops)
        self.assertFalse(any(c.startswith(("PNG","TREE")) for c in self.feed.calls))

    def test_wrong_package_profile_mask_editors_and_injected_labels(self):
        self.system()
        for extra in (dict(app=APPS[1]),dict(base=7),dict(generation=True),dict(front=-1),
                      dict(activity=""),dict(action="ALLOW"),dict(base="4")):
            with patch.dict(self.window,extra):self.assertFalse(self.request())
        for extra in (dict(primary=False),dict(locked=True),dict(awake=False),dict(mask=2),
                      dict(ime_top=-1),dict(activity="pkg.Camera"),dict(dialog_scope=True)):
            with patch.dict(self.feed.state,extra):self.assertFalse(self.request())
        with patch.dict(self.window,activity="pkg.LoginActivity"),self.assertRaisesRegex(pub.LinkError,"protected"):
            self.request()
        self.assertFalse(self.radio.ops)
        self.assertFalse(self.b.provider.requests)

    def test_no_grants_settings_or_coordinates(self):
        self.system()
        with self.assertRaisesRegex(pub.LinkError,"invalid_decision"):
            self.request(decide("允许","request"),decide("escape","ad"))
        self.assertFalse(self.radio.ops)
        self.feed.state.update(package=base.XHS,activity="pkg.SearchActivity")
        self.phone._last=None
        with self.assertRaisesRegex(pub.LinkError,"invalid_decision"):
            self.flow(decide("100,100"),decide("icon-2"))
        self.assertFalse(self.radio.ops)

    def test_no_second_escape_after_same_permission_or_hold(self):
        self.system()
        self.request(decide("escape","request"))
        with self.assertRaisesRegex(pub.LinkError,"observe"):self.request()
        self.assertEqual(self.radio.ops,[["key","ESCAPE"]])
        self.window.update(generation=45)
        with self.assertRaisesRegex(pub.LinkError,"observe"):self.request(decide("hold","request"))
        with self.assertRaisesRegex(pub.LinkError,"observe"):self.request()
        self.assertEqual(self.radio.ops,[["key","ESCAPE"]])

    def test_relabelled_cross_after_wait_does_not_replay(self):
        self.flow(decide("icon-1"))
        self.flow(decide("wait"))
        pub.vision.observe.return_value=pub.replace(self.frame,controls=(("icon-2",(433,803)),))
        with self.assertRaisesRegex(pub.LinkError,"invalid_decision"):
            self.flow(decide("icon-2"),decide("icon-1"))
        self.assertEqual(len(self.radio.ops),1)

    def test_replaced_permission_at_dispatch(self):
        self.system()
        proof=self.phone.permission_window(base.XHS,fresh=True)
        self.feed.state.update(activity="pkg.SearchActivity",package=base.XHS)
        with self.assertRaises(pub.LayoutUnavailable):self.phone.hid.dismiss_request(proof)
        self.assertFalse(self.radio.ops)

    def test_uncertain_and_unknown_input_not_replayed(self):
        self.system()
        self.s["flight"]="key"
        self.assertFalse(self.request())
        self.s["flight"]=None
        with patch.object(self.phone.hid,"dismiss_request",side_effect=HidUncertain),self.assertRaises(HidUncertain):
            self.request(decide("escape","request"))
        with self.assertRaisesRegex(pub.LinkError,"observe"):self.request()
        self.assertFalse(self.radio.ops)
