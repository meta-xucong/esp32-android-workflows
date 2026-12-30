"""Re-entering the right app does not identify the current list."""
from unittest.mock import patch
from xml.etree import ElementTree as ET

from tests.test_public_obstacles import Case,base,setup,pub,decide,PhoneOwnerActive

SEARCH=("review.search_again",{})
WAIT=("ui.wait",{})

def listing(word=setup.NEW):
    t=base.search_card()
    ET.SubElement(t.find("node"),"node",{"package":base.XHS,"class":"android.widget.TextView",
        "text":word,"bounds":"[130,99][820,230]"})
    return t

class Return(Case):
    def setUp(self):
        super().setUp()
        self.s.update(reentries=1,result_page=2,candidates=[dict(base.POST,ref="expired")])
        self.feed.state["activity"]="pkg.PublicHome"
        pub.vision.observe.return_value=pub.replace(self.frame,scope=(b"0",b"pkg.PublicHome",17))
        self.phone._last=None
        self.phone.layout.return_value=base.scene("发现","搜索","生活")

    def old_detail(self, *, attempts=4):
        self.feed.state["activity"]="pkg.DetailActivity"
        self.phone._last=None
        pub.vision.observe.return_value=pub.replace(self.frame,scope=(b"0",b"pkg.DetailActivity",17))
        self.s.update(attempts=attempts,return_scope=self.job.identity(),return_needed=False,
                      works=[{"post":base.POST}],candidates=[],reentries=0)
        self.job.trace("recovery",trigger="LayoutUnavailable",surface="content",
                       choice="ui.obstacle",kind="notice",action="icon-1")
        self.job.trace("dismiss_issued",kind="notice")
        return self.phone.layout.return_value

class Product(Return):
    def test_return_from_covered_finished_work_has_separate_navigation_decision(self):
        tree=self.old_detail()
        self.flow(WAIT,tree=tree)
        self.assertIn("上一作品",self.b.provider.requests[-1]["context"]["rule"])
        offered={t["id"] for t in self.b.provider.requests[-1]["available_tools"]}
        self.assertTrue(offered<={"ui.wait","ui.leave","ui.edge_back","ui.up"})
        self.assertEqual(self.s["events"][-2]["event"],"exposed_return")
        self.assertEqual(self.s["stage"],"results")
        self.assertFalse(self.radio.ops)

    def test_blocked_input_handed_back_on_desktop_can_relaunch_once(self):
        self.s.update(stage="field",attempts=1,candidates=[])
        package,activity=self.phone.home()
        self.feed.state.update(package=package,activity=activity)
        self.phone._last=None
        self.job.resume_empty_search(self.phone)
        self.assertEqual((self.s["stage"],self.s["keyword"]),("launch",setup.NEW))
        self.s["stage"]="field"
        self.s["attempts"]=1
        self.job.resume_empty_search(self.phone)
        self.assertEqual(self.s["stage"],"field")
        self.assertFalse(self.radio.ops)

    def test_resume_covered_feed_then_search_same_word(self):
        task=self.s["id"]
        self.feed.state.update(dialog_scope=1,viewer_layer=True)
        self.phone._last=None
        with self.assertRaises(pub.hid.DialogInterrupted):self.job.guarded_step()
        self.flow(decide("icon-1"),tree=base.scene("发现","推荐"))
        self.feed.state.update(viewer_layer=False)
        self.phone._last=None
        self.b.provider.calls=[SEARCH]
        self.job.guarded_step()
        request=self.b.provider.requests[-1]
        self.assertEqual({v["id"] for v in request["available_tools"]},{"review.search_again","ui.wait"})
        self.assertEqual(request["context"]["trigger"],"lost_result_list")
        self.assertEqual((self.s["stage"],self.s["keyword"],self.s["id"]),("seek",setup.NEW,task))
        self.assertEqual((self.s["result_page"],self.s["candidates"],self.s["sent"]),(1,[],0))
        self.assertEqual(self.s["events"][-1]["event"],"restore_query")
        self.assertEqual([e[0] for e in self.radio.ops],["tap"])

    def test_no_extra_read_on_uninterrupted_work(self):
        self.s.pop("reentries")
        with patch.object(self.job,"step") as step:
            self.job.guarded_step()
            step.assert_called_once()
        self.phone.layout.assert_not_called()

    def test_retained_search_needs_no_model_or_press(self):
        self.feed.state["activity"]="pkg.SearchResults"
        self.phone.layout.return_value=listing()
        self.assertFalse(self.job.recover_result_entry())
        self.assertFalse(self.job.recover_result_entry())
        self.phone.layout.assert_called_once()
        self.assertFalse(self.radio.ops or self.b.provider.requests)

class Compatibility(Return):
    def test_ordinary_return_needs_no_extended_budget(self):
        tree=self.old_detail(attempts=1)
        self.flow(WAIT,tree=tree)
        self.assertNotIn("return_decision_round",self.s)
        self.assertEqual(self.s["attempts"],2)

    def test_resume_stale_selection_and_more_without_open_or_scroll(self):
        for stage in ("choose","more"):
            self.s.update(stage=stage,round=1,restarted_round=None)
            self.b.provider.calls=[SEARCH]
            self.job.guarded_step()
            self.assertEqual(self.s["stage"],"seek")
        self.assertFalse(self.radio.ops)

    def test_existing_choice_is_rebuilt_before_model_sees_cards(self):
        self.s.update(stage="choose")
        self.feed.state["activity"]="pkg.SearchResults"
        self.phone.layout.return_value=listing()
        self.job.app=pub.Xiaohongshu(self.phone,{})
        self.job.guarded_step()
        self.assertEqual(self.s["stage"],"choose")
        self.assertEqual(len(self.s["candidates"]),1)
        self.assertNotEqual(self.s["candidates"][0]["ref"],"expired")
        self.assertFalse(self.radio.ops or self.b.provider.requests)

    def test_wait_then_return_with_prior_work_and_query_intact(self):
        self.s.update(works=[{"title":"saved"}],seen=["old"],round=2)
        self.b.provider.calls=[WAIT,SEARCH]
        self.job.guarded_step()
        self.assertEqual(self.s["stage"],"results")
        self.job.guarded_step()
        self.assertEqual((self.s["stage"],self.s["round"],self.s["keyword"]),("seek",2,setup.NEW))
        self.assertEqual(self.s["seen"],["old"])
        self.assertEqual(self.s["works"],[{"title":"saved"}])
        self.assertFalse(self.radio.ops)

class Counterexamples(Return):
    def test_return_limit_does_not_refresh_on_same_layer_or_another_work(self):
        tree=self.old_detail()
        self.s["return_scope"]="other"
        with self.assertRaisesRegex(pub.LinkError,"recovery_limit"):
            self.flow(WAIT,tree=tree)
        self.s["return_scope"]=self.job.identity()
        self.job.trace("unpressed",trigger="refused")
        with self.assertRaisesRegex(pub.LinkError,"recovery_limit"):
            self.flow(WAIT,tree=tree)
        self.assertFalse(self.radio.ops)

    def test_another_dismissal_cannot_replenish_return_budget_twice(self):
        tree=self.old_detail()
        self.flow(WAIT,tree=tree)
        self.job.trace("dismiss_issued",kind="drawn")
        with self.assertRaisesRegex(pub.LinkError,"recovery_limit"):
            self.flow(WAIT,tree=tree)
        self.assertFalse(self.radio.ops)

    def test_return_does_not_allow_dismissal_on_exposed_editor(self):
        self.old_detail()
        with patch.object(self.phone,"keyboard_visible",return_value=True):
            with self.assertRaisesRegex(pub.LinkError,"recovery_limit"):
                self.flow(WAIT,tree=setup.toolbar(word=""))
        self.assertFalse(self.b.provider.requests)
        self.assertFalse(self.radio.ops)
    def test_no_relaunch_after_dispatched_input_or_in_another_app(self):
        self.s.update(stage="field",attempts=1,candidates=[])
        home=next(iter(pub.human_priority.OEM_HOME_COMPONENTS))
        for key,value in (("flight","frame"),("issued_round",1),("unpressed_query","pending"),
                          ("post",base.POST),("candidates",[base.POST]),("attempts",0)):
            with patch.dict(self.s,{key:value}),patch.object(pub.obs,"foreground",return_value=home):
                self.job.resume_empty_search(self.phone)
                self.assertEqual(self.s["stage"],"field")
        with patch.object(pub.obs,"foreground",return_value=(base.DY,"other.Activity")):
            self.job.resume_empty_search(self.phone)
        self.assertEqual(self.s["stage"],"field")
        self.assertFalse(self.radio.ops)

    def test_feed_echo_or_placeholder_is_not_a_result(self):
        t=listing()
        self.assertFalse(self.job.matches_query(t))
        self.feed.state["activity"]="pkg.SearchResults"
        self.phone._last=None
        t.find("node")[-1].set("showing-hint-text","true")
        self.assertFalse(self.job.matches_query(t))
        self.assertFalse(self.job.matches_query(listing(setup.OLD)))

    def test_editor_selected_work_or_unknown_action_blocks_research(self):
        self.phone.layout.return_value=setup.toolbar()
        with self.assertRaisesRegex(pub.LinkError,"protected_editor"):self.job.guarded_step()
        self.s.update(post=base.POST)
        self.assertFalse(self.job.recover_result_entry())
        self.s.pop("post")
        self.s.update(flight="tap")
        with self.assertRaisesRegex(pub.LinkError,"hid_unknown"):self.job.guarded_step()
        self.assertFalse(self.radio.ops or self.b.provider.requests)

    def test_repeated_reentry_cannot_resubmit(self):
        self.s["restarted_round"]=self.s["round"]
        with self.assertRaisesRegex(pub.LinkError,"observe"):self.job.guarded_step()
        self.assertFalse(self.radio.ops or self.b.provider.requests)

    def test_handback_during_inference_stops_before_input(self):
        self.b.provider.calls=[SEARCH]
        self.switch(lambda:self.feed.state.update(human=True))
        with self.assertRaises(PhoneOwnerActive):self.job.guarded_step()
        self.assertFalse(self.radio.ops)
        self.assertEqual(self.s["stage"],"results")
