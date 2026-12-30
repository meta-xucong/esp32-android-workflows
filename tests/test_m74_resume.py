"""Public-only continuation. Real host and HID cursor with in-memory device endpoints."""
from types import SimpleNamespace
from unittest.mock import Mock,patch
from tests.test_public_frame_gap import Gap,base,setup,pub,plan,decide,HidUncertain
from tests.test_public_return_to_search import Return
from phoneflow.device import usb_return


class Scenario(Gap):
    def notice(self):
        self.feed.state.update(package="",activity="",focus_gap="missing_source")
        self.phone._last=None
        self.s["permission_pending"]="receipt"
        self.job.trace("recovery",trigger="permission_window",surface="system_request",
                       kind="request",action="decline_once",window="receipt",choice="ui.obstacle")
        self.job.trace("dismiss_issued",kind="request")
        self.job.trace("interruption",reason="observe")
        self.port=Mock()
        self.port.run.return_value=SimpleNamespace(output=b"read-only")
        for item in (patch.object(usb_return,"enabled",return_value=True),
                     patch.object(usb_return,"bind",return_value=self.port),
                     patch.object(usb_return.obs,"main_focus",return_value=(base.XHS,"pkg.SearchSubActivity")),
                     patch.object(usb_return.obs,"modal_hint",return_value=False),
                     patch.object(pub.vision,"_pixels",return_value=((1080,2400),b"preview",(),()))):
            item.start()
            self.addCleanup(item.stop)
        self.b.provider.calls=[decide("edge_back","notice")]

    def arm(self):
        self.feed.state.update(public_window=4,handoff_scope=1,dialog_scope=1)
        self.phone.state(fresh=True)
        self.phone.note_hid(SimpleNamespace(name="tap"),base.XHS)

    def transition(self,kind="request"):
        self.feed.state.update(activity="",package="",dialog_scope=1,handoff_scope=1,
                               system_handoff=dict(self.window,kind=kind))
        self.phone._last=None

    def camera(self,*,authorized=True,offset=0):
        self.s["actions"]=1
        self.phone.hid.link["pointer"].update(step=98,travel_x=1079,travel_y=2399,coarse_x=410,coarse_y=904)
        self.radio.s.update(ext=1,corners=1,rapid=1,guided=1)
        self.feed.state.update(pointer_meter=True)
        self.arm()
        if authorized:pub.obstacles.authorize_camera_refusal(self.job)
        self.transition()
        self.feed.state.update(choice_status="plain",plain_negative={
            "group":"camera","bounds":[80,1100,1000,1300],"generation":44,"front":7})
        original=self.feed.metadata
        self.meter=0
        def measured(cmd,control):
            if not cmd.startswith("HOVER "):return original(cmd,control)
            _,pkg,num=cmd.split()
            self.assertEqual(pkg,"org.phoneflow.cast.RequestChoice")
            if num=="0":
                self.meter+=1
                return dict(id=self.meter)
            return dict(id=self.meter,x=540,y=1200+offset)
        self.feed.metadata=measured

    def select(self,*,match=True):
        post=dict(base.POST,keyword=self.s["keyword"])
        self.s.update(stage="open",post=post,candidates=[post])
        app=self.job.app=Mock()
        app.require_view.side_effect=lambda t:t
        app.select.side_effect=lambda item,ref:self.phone.tap(434,806)
        if not match:app.public_panel.side_effect=pub.LayoutUnavailable

    def detail(self):
        self.phone.layout.return_value=base.scene(base.POST["author_name"],base.POST["title"])
        self.feed.state.update(activity="pkg.DetailActivity")


class Product(Scenario):
    def test_app_notice_after_ordinary_refusal(self):
        self.notice()
        pub.obstacles.after_request(self.job)
        self.assertEqual(self.s["stage"],"field")
        self.assertEqual([op[0] for op in self.radio.ops],["drag"])
        self.assertEqual(self.s["events"][-1]["event"],"leave_request_notice")
        pub.obstacles.after_request(self.job)
        self.assertEqual(len(self.radio.ops),1)
        calls=[call.args[0] for call in self.port.run.call_args_list]
        self.assertEqual(calls.count(("exec-out","screencap","-p")),1)
        self.assertTrue(all(args in (("exec-out","screencap","-p"),("shell","dumpsys window")) for args in calls))

    def test_returned_empty_native_row_never_submits_its_hint(self):
        self.native_search()
        t=self.native_row("未选择的提示")
        t.find("node")[1].set("showing-hint-text","true")
        self.assertEqual(pub.hid_navigation.search_bar(t,base.DY,self.phone.hid.display()),("ready",None))
        with self.assertRaises(pub.LayoutUnavailable):
            pub.hid_navigation.search_entry(t,base.DY,self.phone.hid.display())
        self.s["stage"]="seek"
        self.flow(tree=t)
        self.assertEqual(self.s["stage"],"field")
        self.assertFalse(self.radio.ops)

    def test_authorized_plain_negative_in_place(self):
        self.camera()
        self.request(decide("decline_once","request"))
        self.assertEqual([op[0] for op in self.radio.ops],["point","tap"])
        self.assertNotIn("bounds",str(self.b.provider.requests))
        self.assertIsNone(self.job._camera_once)
        with self.assertRaisesRegex(pub.LinkError,"observe"):self.request()
        self.assertEqual(len(self.radio.ops),2)
    def test_worker_replacement_window_to_draft(self):
        self.s.update(keyword=setup.NEW)
        step=pub.Review.step
        placed=[]
        def interrupt(job):
            if job.state["stage"]=="results" and not placed:
                placed.append(True)
                self.arm()
                self.transition()
            return step(job)
        original=self.phone.hid.dismiss_request
        def escape(proof,**options):
            result=original(proof,**options)
            self.feed.state.update(activity="pkg.SearchActivity",package=base.XHS)
            self.feed.state.pop("system_handoff")
            return result
        with patch.object(self.phone.hid,"dismiss_request",escape),patch.object(pub.Review,"step",interrupt):
            state=self.background(decide("back","request"),plan.CHOOSE,plan.DRAFT)
        self.assertEqual(self.radio.ops.count(["key","BACK"]),1)
        self.assertEqual(state["keyword"],setup.NEW)
        self.assertNotIn("permission_pending",state)
        self.assertNotIn("pkg.SearchActivity",str(self.b.provider.requests[0]))
        self.assertFalse(any("PNG" in c for c in self.feed.calls))

    def test_unowned_native_search_is_exit_only(self):
        self.native_search()
        tree=self.phone.layout.return_value=self.native_row("不应传出或修改的旧词")
        with self.assertRaises(pub.LayoutUnavailable):
            pub.hid_navigation.search_entry(tree,base.DY,self.phone.hid.display())
        self.flow(("ui.leave",{}),tree=tree)
        self.assertEqual(self.s["stage"],"seek")
        self.assertEqual([v[0] for v in self.radio.ops],["tap"])
        request=self.b.provider.requests[-1]
        self.assertEqual({x["id"] for x in request["available_tools"]},{"ui.wait","ui.leave"})
        self.assertNotIn("不应传出",str(request)+str(self.s))
        self.assertNotIn("image",str(request["context"]))

    def test_open_ack_lost_once_only(self):
        self.select()
        with self.lost(self.detail,operation="tap"):self.job.guarded_step()
        self.assertEqual([v[0] for v in self.radio.ops],["tap"])
        self.assertEqual((self.s["flight"],self.s["stage"],self.s["actions"]),(None,"detail",1))
        self.assertEqual(self.phone.control.metrics["hid_open_reconciled"],1)


class Compatibility(Return):
    def test_unchanged_detail_after_physical_back_can_use_edge_only_once(self):
        self.old_detail(attempts=1)
        self.s.update(reentries=2,restored_return_entry=2,restarted_round=1,edge_detail_round=1,
                      works=[{"post":dict(base.POST,keyword=self.s["keyword"])}])
        self.job.trace("recovery",trigger="restored_detail",choice="ui.leave",surface="content")
        self.job.app=Mock()
        self.b.provider.calls=[("ui.edge_back",{})]
        with patch.object(self.job,"matches_query",return_value=False):
            self.assertTrue(self.job.recover_result_entry())
            with self.assertRaisesRegex(pub.LinkError,"observe"):self.job.recover_result_entry()
        tools=self.b.provider.requests[-1]["available_tools"]
        self.assertEqual({"ui.edge_back","ui.wait"},{v["id"] for v in tools})
        self.assertEqual([r[0] for r in self.radio.ops],["drag"])

    def test_reconnect_proves_exact_finished_item_before_return(self):
        self.old_detail(attempts=1)
        self.s.update(reentries=2,return_scope="expired",restarted_round=1,
                      works=[{"post":dict(base.POST,keyword=self.s["keyword"])}])
        self.job.app=Mock()
        self.b.provider.calls=[("ui.edge_back",{})]
        with patch.object(self.job,"matches_query",return_value=False):
            self.assertTrue(self.job.recover_result_entry())
            self.assertEqual(self.s["return_scope"],self.job.identity())
            self.assertNotEqual(self.s.get("resolved_entry"),2)
            with self.assertRaisesRegex(pub.LinkError,"observe"):self.job.recover_result_entry()
        self.assertEqual([r[0] for r in self.radio.ops],["drag"])

    def test_reconnect_unrelated_detail_never_gains_old_identity(self):
        self.old_detail(attempts=1)
        self.s.update(reentries=2,return_scope="expired",restarted_round=1,
                      works=[{"post":dict(base.POST,keyword=self.s["keyword"])}])
        self.job.app=Mock()
        self.job.app.public_panel.side_effect=pub.LayoutUnavailable
        with patch.object(self.job,"matches_query",return_value=False),self.assertRaisesRegex(pub.LinkError,"observe"):
            self.job.recover_result_entry()
        self.assertEqual(self.s["return_scope"],"expired")
        self.assertFalse(self.radio.ops)

    def test_resumed_replan_still_owns_the_saved_work(self):
        tree=self.old_detail(attempts=2)
        self.s.update(stage="seek",restarted_round=1,edge_detail_round=1,
                      works=[{"post":dict(base.POST,keyword=self.s["keyword"])}])
        self.job.app=Mock()
        self.flow(("ui.edge_back",{}),tree=tree)
        self.assertEqual((self.s["stage"],len(self.s["works"])),("results",1))
        self.assertEqual([r[0] for r in self.radio.ops],["drag"])
        self.assertIn("restore_return",[e["event"] for e in self.s["events"]])

    def test_post_upgrade_desktop_after_failed_permission_navigation(self):
        self.s.update(stage="field",attempts=0,candidates=[],field_reentry=1)
        package,activity=self.phone.home()
        self.feed.state.update(package=package,activity=activity)
        self.phone._last=None
        self.job.trace("recovery",surface="system_request",action="edge_back",window="prior")
        self.job.trace("interruption",reason="observe")
        self.job.resume_empty_search(self.phone)
        self.assertEqual(self.s["stage"],"launch")
        self.s.update(stage="field")
        self.job.trace("interruption",reason="observe")
        self.job.resume_empty_search(self.phone)
        self.assertEqual(self.s["stage"],"field")
        self.assertFalse(self.radio.ops)

    def test_old_observer_suspended_before_first_attempt(self):
        self.s.update(stage="field",attempts=0,candidates=[])
        package,activity=self.phone.home()
        self.feed.state.update(package=package,activity=activity)
        self.phone._last=None
        self.job.trace("interruption",reason="observe")
        with patch.dict(self.s,{"flight":"frame"}):
            self.job.resume_empty_search(self.phone)
            self.assertEqual(self.s["stage"],"field")
        self.job.resume_empty_search(self.phone)
        self.assertEqual((self.s["stage"],self.s["keyword"]),("launch",setup.NEW))
        self.assertFalse(self.radio.ops)

    def test_proven_completed_detail_after_popup(self):
        tree=self.old_detail()
        self.s["works"]=[{"post":dict(base.POST,keyword=self.s["keyword"])}]
        self.s.update(panel_closed_round=1,edge_detail_round=1,return_decision_round=1)
        self.job.app=Mock()
        self.flow(("ui.edge_back",{}),tree=tree)
        self.assertEqual([v[0] for v in self.radio.ops],["drag"])
        self.assertEqual(self.s["edge_detail_round"],[1,base.POST["ref"]])
        self.assertEqual(self.s["return_decision_round"],[1,base.POST["ref"]])
        self.assertEqual(self.s["stage"],"results")
        self.assertEqual(len(self.s["works"]),1)

    def test_incompatible_last_work_does_not_enable_gesture(self):
        tree=self.old_detail()
        self.s["works"]=[{"post":dict(base.POST,keyword=self.s["keyword"],platform="douyin")}]
        self.job.app=Mock()
        self.flow(("ui.wait",{}),tree=tree)
        self.assertNotIn("ui.edge_back",{x["id"] for x in self.b.provider.requests[-1]["available_tools"]})


class Counterexamples(Scenario):
    def test_no_usb_without_opt_in_or_if_prompt_or_other_app(self):
        self.notice()
        with patch.object(usb_return,"enabled",return_value=False):
            pub.obstacles.after_request(self.job)
        self.port.run.assert_not_called()
        for focus in (("android","GrantPermissionsActivity"),(base.DY,"old.SearchActivity"),
                      (base.XHS,"pkg.ChatActivity"),None):
            with patch.object(usb_return.obs,"main_focus",return_value=focus),self.assertRaises(pub.LinkError):
                pub.obstacles.after_request(self.job)
        self.assertFalse(any(c.args[0][0]=="exec-out" for c in self.port.run.call_args_list))
        self.assertFalse(self.radio.ops)

    def test_notice_changed_during_decision(self):
        self.notice()
        focus=(base.XHS,"pkg.SearchSubActivity")
        with patch.object(usb_return.obs,"main_focus",side_effect=[focus,focus,(base.XHS,"pkg.SearchActivity")]),self.assertRaises(pub.LinkError):
            pub.obstacles.after_request(self.job)
        self.assertFalse(self.radio.ops)

    def test_no_second_exit_from_same_editor(self):
        self.native_search()
        tree=self.phone.layout.return_value=self.native_row("原来的输入")
        self.flow(("ui.leave",{}),tree=tree)
        self.assertFalse(self.job.leave_unowned_search(tree,self.job.identity()))
        other=self.phone.layout.return_value=self.native_row("下一层")
        self.flow(("ui.leave",{}),tree=other)
        self.assertFalse(self.job.leave_unowned_search(tree,self.job.identity()))
        self.assertEqual([r[0] for r in self.radio.ops],["tap","tap"])

    def test_no_model_grant_or_coordinate_if_not_authorized(self):
        self.camera(authorized=False)
        self.request(decide("wait","request"))
        self.assertNotIn("decline_once",str(self.b.provider.requests))
        self.assertFalse(self.radio.ops)

    def test_pointer_on_another_choice_cannot_press(self):
        self.camera(offset=76)
        with self.assertRaises(pub.hid.HidUnavailable):
            self.request(decide("decline_once","request"))
        self.assertTrue(self.radio.ops)
        self.assertTrue(all(op[0]=="point" for op in self.radio.ops))

    def test_other_request_or_change_cannot_reuse_camera(self):
        self.camera()
        proof=self.phone.permission_window(base.XHS,fresh=True)
        for patch_value in (dict(front=55),dict(generation=True),dict(group="microphone"),
                            dict(bounds=[80,10,860,12]),dict(bounds=[False,10,860,130])):
            with patch.dict(self.feed.state["plain_negative"],patch_value):
                self.phone.state(fresh=True)
                self.assertIsNone(self.phone.plain_negative(proof))
        self.phone.note_hid(SimpleNamespace(name="key"),base.XHS)
        self.assertFalse(pub.obstacles.refusal_current(self.job,self.job._camera_once,proof))
        self.assertFalse(self.radio.ops)
    def test_no_tap_or_wrong_caller_cannot_claim_front(self):
        self.transition()
        self.assertIsNone(self.phone.permission_window(base.XHS,fresh=True))
        self.feed.state.update(activity="pkg.SearchActivity",package=base.XHS)
        self.feed.state.pop("system_handoff")
        self.arm()
        self.transition()
        obj=self.feed.state["system_handoff"]
        for key,wrong in (("app",base.DY),("base",5),("base",True),("kind","submit"),
                          ("activity","pkg.Editor"),("front",4)):
            with patch.dict(obj,{key:wrong}):
                self.assertIsNone(self.phone.permission_window(base.XHS,fresh=True))
        with patch.dict(self.feed.state,{"permission_window":self.window}):
            self.assertIsNone(self.phone.permission_window(base.XHS,fresh=True))
        self.assertFalse(self.radio.ops)

    def test_settings_never_grant(self):
        self.s["actions"]=1
        self.arm()
        self.transition("settings")
        self.request(decide("back","settings"))
        self.assertEqual(self.b.provider.requests[0]["context"]["trigger"],"app_settings")
        self.assertEqual(self.radio.ops,[["key","BACK"]])
        with self.assertRaisesRegex(pub.LinkError,"observe"):self.request()

    def test_same_request_still_present_allows_only_one_other_navigation(self):
        self.s["actions"]=1
        self.arm()
        self.transition()
        self.request(decide("back","request"))
        self.b.provider.calls=[decide("edge_back","request")]
        self.job.guarded_step()
        self.assertEqual([v[0] for v in self.radio.ops],["key","drag"])
        self.assertEqual(self.radio.ops[0],["key","BACK"])
        with self.assertRaisesRegex(pub.LinkError,"observe"):self.job.guarded_step()
        self.assertEqual(len(self.radio.ops),2)

    def test_identity_mismatch_does_not_replay(self):
        self.select(match=False)
        with self.lost(self.detail,operation="tap"),self.assertRaises(HidUncertain):
            self.job.guarded_step()
        self.assertEqual(self.s["flight"],"tap")
        self.assertEqual([v[0] for v in self.radio.ops],["tap"])

    def test_unowned_changed_while_waiting(self):
        self.native_search()
        tree=self.native_row("不同的输入")
        self.phone.layout.return_value=self.native_row("用户接管后修改")
        with self.assertRaises(pub.LinkError):self.flow(("ui.leave",{}),tree=tree)
        self.assertFalse(self.radio.ops)
        self.assertEqual(self.s["stage"],"field")
