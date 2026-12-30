"""Separate popup layer, visible native control, AI choice and original cursor."""
from copy import deepcopy
from unittest.mock import patch
from xml.etree import ElementTree as ET

from tests import test_m69_public_search as support, test_m56_public as public
from phoneflow.assistant import public_review as pub
from phoneflow.device.cast import CastPhone

FOLD=("ui.collapse",{})


def mounted():
    tree=public.prior_results()
    content=tree.find("node")
    for n in content.iter("node"):
        n.set("enabled","true")
        n.set("visible-to-user","true")
    def node(parent,box,word="",tap=False):
        return ET.SubElement(parent,"node",{"class":"android.view.View","package":public.XHS,
             "enabled":"true","clickable":str(tap).lower(),"text":word,"bounds":box})
    layer=node(content,"[0,0][1080,2400]",tap=True)
    node(layer,"[0,375][1080,2400]")
    panel=node(layer,"[0,375][1080,1862]")
    node(panel,"[0,375][1080,1718]","不同的菜单标题")
    footer=node(panel,"[0,1718][1080,1862]")
    node(footer,"[0,1718][539,1862]","重置",True)
    fold=node(footer,"[541,1718][1080,1862]",tap=True)
    node(fold,"[792,1765][876,1814]","收起")
    return tree


def outside_sheet(word=support.NEW):
    # Underlying results and the focused public query are exposed at
    # the same time as a clipped, separately labelled backdrop.
    tree=support.toolbar(word=word)
    root=tree.find("node")
    root[-1].set("clickable","false")
    def view(parent,box,name="",tap=False):
        return ET.SubElement(parent,"node",{"class":"android.view.View","package":public.XHS,
             "enabled":"true","clickable":str(tap).lower(),"content-desc":name,"bounds":box})
    layer=view(root,"[0,366][1080,2400]")
    base=view(layer,"[0,1560][1080,2400]")
    view(base,"[0,1560][1080,2400]","关闭排序",True)
    panel=view(layer,"[0,366][1080,1764]")
    view(panel,"[552,1608][1032,1716]","查看结果",True)
    view(root,"[993,231][1044,363]","排序，按钮",True)
    return tree


class Example(support.Fixture):
    def setUp(self):
        super().setUp()
        self.s.update(stage="seek",attempts=4)
        self.tree=mounted()
        self.phone.layout.return_value=self.tree
        self.layer=self.tree.find("node")[-1]
        self.button=self.layer[-1][-1][-1]
        self.caption=self.button[0]

    def attempt(self,*calls):
        self.b.provider.calls=list(calls or [FOLD])
        self.job.interrupt("LayoutUnavailable",tree=self.tree)

    def active_results(self,stage="results"):
        self.tree.find("node")[1].set("text",support.NEW)
        self.s.update(stage=stage,attempts=0,issued_round=1,result_page=2)
        self.feed.panel=ET.tostring(self.tree)
        self.phone.public_read=True

    def outside(self,word=support.NEW):
        self.tree=outside_sheet(word)
        self.phone.layout.return_value=self.tree
        self.feed.panel=ET.tostring(self.tree)
        self.phone.public_read=True
        self.s.update(stage="results" if word==support.NEW else "seek",attempts=0)
        self.layer=self.tree.find("node")[-2]
        self.shade=self.layer[0][0]
        self.toggle=self.tree.find("node")[-1]


class Product(Example):
    def test_actual_seek_dispatches_old_overlay_to_worker_before_ocr(self):
        self.outside(support.OLD)
        self.phone.layout.side_effect=lambda:CastPhone.layout(self.phone)
        with patch.object(self.phone,"capture",side_effect=AssertionError("OCR under a sheet")):
            with self.assertRaises(pub.hid.DialogInterrupted) as interrupted:
                self.job.guarded_step()
        self.assertFalse(self.radio.ops)
        self.assertEqual(self.s["stage"],"seek")
        self.b.provider.calls=[FOLD]
        self.job.interrupt("DialogInterrupted",tree=interrupted.exception.tree)
        self.assertEqual([op[0] for op in self.radio.ops],["tap"])
        self.assertEqual(self.s["stage"],"seek")
        self.assertEqual(self.s["events"][-1]["event"],"collapse_panel")

    def test_focused_query_under_clipped_overlay_never_opens_a_tile(self):
        self.outside()
        self.s.update(issued_round=1,result_page=2)
        with self.assertRaises(pub.hid.DialogInterrupted) as interrupted:
            CastPhone.layout(self.phone)
        self.b.provider.calls=[FOLD]
        with patch.object(self.phone,"tap",wraps=self.phone.tap) as tap:
            self.job.interrupt("DialogInterrupted",tree=interrupted.exception.tree)
            tap.assert_called_once_with(540,2082)
        self.assertEqual((self.s["stage"],self.s["result_page"],self.s["issued_round"]),("results",2,1))
        self.assertEqual(self.s["candidates"],[])
        self.assertEqual(self.b.provider.requests[0]["context"]["control"],"关闭排序")
        self.assertEqual(self.feed.calls.count("TREE "+public.XHS),1)

    def test_prior_query_under_sheet_is_not_reset_during_fold(self):
        self.outside(support.OLD)
        self.attempt()
        self.assertEqual([op[0] for op in self.radio.ops],["tap"])
        self.assertEqual(self.s["stage"],"seek")
        self.assertNotIn("reset_round",self.s)
        self.assertEqual({v["id"] for v in self.b.provider.requests[0]["available_tools"]},{"ui.collapse","ui.wait"})

    def test_covered_tiles_not_offered_until_worker_folds_sheet(self):
        self.active_results()
        with self.assertRaises(pub.hid.DialogInterrupted) as err:
            CastPhone.layout(self.phone)
        self.assertEqual(self.s["candidates"],[])
        self.assertFalse(self.radio.ops)
        self.b.provider.calls=[FOLD]
        self.job.interrupt("DialogInterrupted",tree=err.exception.tree)
        self.assertEqual([r[0] for r in self.radio.ops],["tap"])
        self.assertEqual((self.s["stage"],self.s["result_page"],self.s["issued_round"]),("results",2,1))
        self.assertEqual(self.b.provider.requests[0]["context"]["pending"],"results")
        self.assertTrue(self.phone.public_read)
        self.assertEqual(self.feed.calls.count("TREE "+public.XHS),1)

    def test_same_pending_card_after_obstructed_open(self):
        self.active_results("open")
        post=dict(public.POST,keyword=support.NEW)
        self.s.update(post=post,candidates=[post],number=1)
        self.attempt()
        self.assertEqual((self.s["post"],self.s["stage"],self.s["number"]),(post,"open",1))
        self.assertEqual([op[0] for op in self.radio.ops],["tap"])

    def test_separate_menu_when_standard_keys_were_ineffective(self):
        job_id=self.s["id"]
        with patch.object(self.phone,"tap",wraps=self.phone.tap) as tap:
            self.attempt()
            tap.assert_called_once_with(834,1789)
        self.assertEqual((self.s["id"],self.s["stage"],self.s["keyword"]),(job_id,"seek",support.NEW))
        req=self.b.provider.requests[0]
        self.assertEqual({t["id"] for t in req["available_tools"]},{"ui.collapse","ui.wait"})
        self.assertEqual(req["context"]["control"],"收起")
        self.assertIn("image",req["last_result"][0])
        self.assertEqual(self.s["events"][-1]["event"],"collapse_panel")
        self.assertEqual(self.s["sent"],0)

    def test_on_first_encounter_no_blind_back(self):
        self.s.update(attempts=0)
        self.attempt()
        self.assertEqual([r[0] for r in self.radio.ops],["tap"])
        self.assertEqual(self.s["collapsed_round"],1)


class Compatibility(Example):
    def test_missing_layout_still_allows_toolbar_ocr(self):
        from phoneflow.device.hid_vision import locate
        self.phone.layout.side_effect=pub.LayoutUnavailable
        image=b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"+bytes.fromhex("0000043800000960")
        with patch.object(self.phone,"capture",return_value=image):
            hit=locate(self.phone,public.XHS,self.phone.hid.display(),
                pub.hid_navigation.TARGETS["xhs"]["search"],reader=lambda *_:[("搜索",(953,155))])
        self.assertEqual(hit.source,"ocr")
        self.assertFalse(self.radio.ops)

    def test_translated_backdrop_and_moved_edge(self):
        self.outside()
        self.shade.set("content-desc","Dismiss options")
        self.toggle.set("content-desc","options, button")
        self.switch(lambda:self.layer[1].set("bounds","[0,366][1080,1700]"))
        self.attempt()
        self.assertEqual(self.s["events"][-1]["event"],"panel_changed")
        self.assertFalse(self.radio.ops)

    def test_missing_toggle_does_not_expose_underlying_results(self):
        self.outside()
        self.toggle.set("content-desc","其他")
        self.attempt(("ui.obstacle",{"kind":"other","action":"wait"}))
        self.assertEqual({v["id"] for v in self.b.provider.requests[0]["available_tools"]},{"ui.wait","ui.obstacle"})
        self.assertFalse(self.radio.ops)

    def test_anonymous_sheet_triggers_visual_choice_without_footer_labels(self):
        self.caption.set("text","")
        self.active_results()
        with self.assertRaises(pub.hid.DialogInterrupted) as err:
            CastPhone.layout(self.phone)
        self.b.provider.calls=[("ui.obstacle",{"kind":"other","action":"wait"})]
        self.job.interrupt("DialogInterrupted",tree=err.exception.tree)
        tools={item["id"] for item in self.b.provider.requests[0]["available_tools"]}
        self.assertEqual(tools,{"ui.wait","ui.obstacle"})
        self.assertFalse(self.radio.ops)

    def test_hold_cannot_commit_a_failed_work_on_next_tick(self):
        self.s.update(stage="detail",post=public.POST)
        self.job.trace("recovery",choice="ui.obstacle",action="hold",surface="overlay")
        with self.assertRaisesRegex(pub.LinkError,"observe"):self.attempt()
        self.assertEqual(self.s["post"],public.POST)
        self.assertFalse(self.b.provider.requests)

    def test_earlier_panel_cannot_consume_newly_submitted_list_budget(self):
        self.attempt()
        self.active_results()
        self.attempt()
        self.assertEqual(len(self.radio.ops),2)
        self.assertEqual(self.s["stage"],"results")
        with self.assertRaisesRegex(pub.LinkError,"recovery_limit"):self.attempt()

    def test_custom_drawn_layer_can_still_use_normal_visual_recovery(self):
        self.tree=ET.fromstring("<hierarchy/>")
        self.s.update(attempts=0)
        self.attempt(support.WAIT)
        self.assertIn("image",self.b.provider.requests[0]["last_result"][0])
        self.assertNotIn("ui.collapse",{t["id"] for t in self.b.provider.requests[0]["available_tools"]})
        self.assertFalse(self.radio.ops)

    def test_wait_then_collapse_translated_control(self):
        self.caption.set("text","Collapse")
        self.attempt(support.WAIT)
        self.assertFalse(self.radio.ops)
        self.attempt()
        self.assertEqual(len(self.radio.ops),1)
        self.assertEqual(self.s["attempts"],0)

    def test_moved_layer_replans_without_stale_press(self):
        self.switch(lambda:self.caption.set("bounds","[712,1765][796,1814]"))
        self.attempt()
        self.assertEqual(self.s["events"][-1]["event"],"panel_changed")
        self.assertFalse(self.radio.ops)
        self.attempt()
        self.assertEqual(len(self.radio.ops),1)

    def test_flag_stays_bounded_after_stale_and_wait(self):
        self.attempt(support.WAIT)
        self.attempt(support.WAIT)
        with self.assertRaisesRegex(pub.LinkError,"recovery_limit"):self.attempt()
        self.assertFalse(self.radio.ops)


class Counterexamples(Example):
    def test_covered_toolbar_is_not_an_ocr_target_even_if_text_is_visible(self):
        from phoneflow.device.hid_vision import locate
        self.phone.layout.side_effect=pub.hid.DialogInterrupted(self.tree)
        for app in ("xhs","douyin"):
            for target in pub.hid_navigation.TARGETS[app].values():
                with self.assertRaises(pub.hid.DialogInterrupted) as interrupted:
                    locate(self.phone,self.job.package,self.phone.hid.display(),target,
                           reader=lambda *_:self.fail("the underlying text was made actionable"))
                self.assertIs(interrupted.exception.tree,self.tree)
        self.assertFalse(self.radio.ops)

    def test_unknown_old_editor_never_grants_backdrop_or_reset(self):
        self.outside("用户写的词")
        with self.assertRaisesRegex(pub.LinkError,"protected_editor"):self.attempt()
        self.assertFalse(self.b.provider.requests)
        self.assertFalse(self.radio.ops)

    def test_unrelated_or_ambiguous_outside_targets_are_blocked(self):
        for field,value in (("text","确认"),("content-desc","关闭排序并发布"),("password","true"),
                            ("bounds","[0,1560][1080,1700]"),("visible-to-user","false")):
            self.outside()
            self.shade.set(field,value)
            self.assertIsNone(self.job.expanded_panel(self.tree))
        self.outside()
        self.tree.find("node").append(deepcopy(self.toggle))
        self.assertIsNone(self.job.expanded_panel(self.tree))
        self.outside()
        self.layer[1].set("bounds","[0,366][1080,2360]")
        self.assertIsNone(self.job.expanded_panel(self.tree))
        self.outside()
        self.tree.find("node")[1].set("showing-hint-text","true")
        self.assertIsNone(self.job.expanded_panel(self.tree))
        self.assertFalse(self.radio.ops)

    def test_same_action_unavailable_on_replaced_list_or_card(self):
        self.active_results("open")
        self.s.update(post=public.POST)
        self.assertIsNone(self.job.expanded_panel(self.tree))
        self.s["post"]=dict(public.POST,keyword=support.NEW)
        self.switch(lambda:self.tree.find("node")[1].set("text","不同的搜索"))
        self.attempt()
        self.assertEqual(self.s["events"][-1]["event"],"panel_changed")
        self.assertFalse(self.radio.ops)

    def test_hidden_offscreen_or_labelled_artwork_is_not_a_backdrop(self):
        self.active_results()
        for attrs in ({"text":"正文图片"},{"visible-to-user":"false"},{"bounds":"[-2,10][1060,2400]"},
                      {"package":"other.app"},{"bounds":"[100,200][202,310]"}):
            t=deepcopy(self.tree)
            t.find("node")[-1][0].attrib.update(attrs)
            self.feed.panel=ET.tostring(t)
            if "package" in attrs:
                with self.assertRaises(pub.LayoutUnavailable) as err:CastPhone.layout(self.phone)
                self.assertNotIsInstance(err.exception,pub.hid.DialogInterrupted)
            else:self.assertIsNotNone(CastPhone.layout(self.phone))
            self.assertIsNone(self.job.expanded_panel(t))
        self.assertFalse(self.radio.ops)

    def test_no_reset_confirm_or_lookalike_behind(self):
        for text in ("重置","确定","确认","收起并发布","选择联系人","取消并删除","收起所有评论"):
            self.caption.set("text",text)
            self.assertIsNone(pub.hid_navigation.collapse_control(self.phone,self.tree,public.XHS))
        self.caption.set("text","收起")
        self.tree.find("node").remove(self.layer)
        self.tree.find("node").append(self.button)
        self.assertIsNone(self.job.expanded_panel(self.tree))
        self.assertFalse(self.radio.ops)

    def test_phone_and_action_scope(self):
        for field,val in (("flight","tap"),("post",public.POST),("stage","open"),("stage","submit"),
                          ("issued_round",1),("candidates",[public.POST])):
            with patch.dict(self.s,{field:val}):self.assertFalse(self.job.expanded_panel(self.tree))
        with patch.object(self.phone,"keyboard_visible",return_value=True):
            self.assertFalse(self.job.expanded_panel(self.tree))
        with self.assertRaisesRegex(pub.LinkError,"invalid_decision"):
            self.attempt(("ui.collapse",{"x":143}),("ui.close",{"label":"重置"}))
        self.assertFalse(self.radio.ops)

    def test_ambiguity_and_mislabel(self):
        footer=self.layer[-1][-1]
        second=deepcopy(self.button)
        footer.append(second)
        self.assertIsNone(self.job.expanded_panel(self.tree))
        footer.remove(second)
        self.button.set("content-desc","重置")
        self.assertIsNone(self.job.expanded_panel(self.tree))
        self.assertFalse(self.radio.ops)

    def test_unchanged_after_press_is_not_a_second_authorization(self):
        self.attempt()
        with self.assertRaisesRegex(pub.LinkError,"recovery_limit"):self.attempt()
        self.assertEqual(len(self.radio.ops),1)
