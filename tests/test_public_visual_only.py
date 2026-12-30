"""Missing semantics, countdown interruptions and mixed Windows workers. Offline only."""
from concurrent.futures import ThreadPoolExecutor
import os
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch
from xml.etree import ElementTree as ET

from phoneflow.assistant import model,visual_interruptions as vision
from phoneflow.device import cast_transport as transport
from tests.test_public_obstacles import Case,decide,pub,base,setup


ROWS=[(setup.NEW,(390,148)),("其他选项",(318,1740)),("收起",(817,1740))]


def returned(case):
    case.job.identity()
    case.s.update(stage="results",result_page=1,issued_round=1,candidates=[])
    case.job.trace("recovery",choice="ui.obstacle",surface="visual_only",action="edge_back",kind="other")
    case.job.trace("dismiss_issued",kind="other")
    tree=setup.toolbar(word="建议词")
    tree.find("node")[1].attrib.update({"resource-id":"pkg:id/et_search_kw","showing-hint-text":"true"})
    tree.find("node")[-1].set("clickable","false")
    case.phone.layout.return_value=tree
    return tree


class Product(Case):
    def test_edge_overshoot_can_research_only_the_current_word(self):
        tree=returned(self)
        self.flow(("review.search_again",{}),tree=tree)
        self.assertEqual((self.s["stage"],self.s["keyword"],self.s["restarted_round"]),("field",setup.NEW,1))
        self.assertNotIn("issued_round",self.s)
        req=self.b.provider.requests[0]
        self.assertEqual({t["id"] for t in req["available_tools"]},{"review.search_again","ui.wait"})
        self.assertLess(pub.vision.observe.call_args.kwargs["toolbar_bottom"],.2)
        self.assertNotIn("建议词",str(req))
        self.assertFalse(self.radio.ops)

    def test_footer_candidate_requires_both_a_border_and_the_visible_original_word(self):
        w,h=400,800
        data=bytes([235])*(w*628*4)+bytes([90])*(w*172*4)
        rows=[(setup.NEW,(134,58)),("类别",(52,189)),("时间",(88,252)),
              ("重置",(94,600)),("^收起",(310,600))]
        feed=SimpleNamespace(pixels=lambda *_:(w,h,data),locations=lambda *_:rows,
                             region_jpeg=lambda *a,**kw:b"\xff\xd8payload")
        with patch.dict("sys.modules",{"phoneflow.device.windows_ocr":feed}),\
             patch.object(vision,"close_marks",return_value=[(335,65)]):
            self.assertEqual(vision._pixels(b"",1,fold_query=setup.NEW)[2],(("收起",(310,600)),))
            self.assertEqual(vision._pixels(b"",1,fold_query=setup.OLD)[2],())
            data=bytes(w*h*4)
            self.assertEqual(vision._pixels(b"",1,fold_query=setup.NEW)[2],())

    def test_visual_sheet_offers_one_fixed_gesture_not_coordinates(self):
        frame=pub.replace(self.frame,fold_query=setup.NEW,sheet_edge=1710)
        pub.vision.observe.return_value=frame
        self.flow(decide("edge_back"),tree=ET.fromstring("<hierarchy/>"))
        self.assertEqual([o[0] for o in self.radio.ops],["drag"])
        self.assertEqual(self.s["stage"],"results")
        self.assertEqual(self.s["events"][-1]["event"],"dismiss_issued")
        self.assertNotIn("edge_back",pub.obstacles.options(self.s,frame)["actions"])

    def test_visual_only_choice_is_inferred_and_bound_to_the_original_query(self):
        frame=pub.replace(self.frame,controls=(ROWS[-1],),fold_query=setup.NEW,sheet_edge=1800)
        pub.vision.observe.return_value=frame
        self.s.update(result_page=2,issued_round=1)
        self.flow(decide("收起"),tree=ET.fromstring("<hierarchy/>"))
        req=self.b.provider.requests[0]
        self.assertEqual(req["context"]["surface"],"visual_only")
        self.assertIn("image",req["last_result"][0])
        self.assertEqual({x["id"] for x in req["available_tools"]},{"ui.wait","ui.obstacle"})
        self.assertEqual([op[0] for op in self.radio.ops],["tap"])
        self.assertEqual((self.s["stage"],self.s["result_page"],self.s["issued_round"]),("results",2,1))
        self.assertEqual([c.kwargs.get("fold_query") for c in pub.vision.observe.call_args_list],
                         [setup.NEW,setup.NEW])

    def test_proposals_use_the_existing_ocr_only(self):
        self.assertEqual(vision._fold_target(ROWS,1080,2400,setup.NEW),ROWS[-1])
        for caption in ("^收起","∧ 收起","⌃收起"):
            self.assertEqual(vision._fold_target(ROWS[:-1]+[(caption,ROWS[-1][1])],1080,2400,setup.NEW),ROWS[-1])
        alternate=[("Mountain",(140,46)),("Collapse",(98,450)),("Other",(301,450))]
        self.assertEqual(vision._fold_target(alternate,400,800,"Mountain"),alternate[1])

    def test_missing_clickable_allows_only_the_empty_field(self):
        toolbar=setup.toolbar(word="")
        field=toolbar.find("node")[1]
        del field.attrib["clickable"]
        field.set("resource-id","reader:id/et_search_kw")
        entry=pub.hid_navigation.search_entry(toolbar,base.XHS,base.DISPLAY)
        self.assertEqual((entry.x,entry.y),(425,164))


class Compatibility(Case):
    def test_wait_for_empty_field_then_recover_without_any_navigation(self):
        tree=returned(self)
        self.flow(setup.WAIT,tree=tree)
        self.assertEqual(self.s["stage"],"results")
        self.flow(("review.search_again",{}),tree=tree)
        self.assertEqual(self.s["stage"],"field")
        self.assertFalse(self.radio.ops)

    def test_draft_appears_while_lease_is_released(self):
        tree=returned(self)
        self.switch(lambda:tree.find("node")[1].set("showing-hint-text","false"))
        self.flow(("review.search_again",{}),tree=tree)
        with self.assertRaises(pub.DraftInUse):self.job.step()
        self.assertFalse(self.radio.ops)

    def test_dark_light_and_rescaled_footer_edges(self):
        for w,h in ((540,1200),(720,1600),(1080,2400)):
            rows=[(setup.NEW,(w//3,h//13))]+[("item",(w//3,h*i//10)) for i in range(2,6)]
            for top,lower in ((10,130),(245,72)):
                y=h*7//10
                data=bytes([top])*(y*w*4)+bytes([lower])*((h-y)*w*4)
                self.assertLessEqual(abs(vision._sheet_edge(rows,w,h,data,setup.NEW)-y),h//300)
                self.assertFalse(vision._sheet_edge(rows,w,h,data,setup.OLD))
                self.assertFalse(vision._sheet_edge(rows,w,h,bytes(len(data)),setup.NEW))

    def test_long_countdown_hands_back_lease_instead_of_failing_the_work(self):
        self.s.update(stage="open",post=base.POST,attempts=3,page=2)
        self.flow(decide("wait","ad"))
        with self.assertRaisesRegex(pub.LinkError,"observe"):self.flow()
        self.assertEqual((self.s["post"],self.s["page"]),(base.POST,2))
        self.assertFalse(self.radio.ops)
        self.flow(decide("escape","ad"))
        self.assertEqual(self.radio.ops,[["key","ESCAPE"]])

    def test_late_ad_during_comment_read_does_not_discard_original_post(self):
        self.s.update(stage="read",post=base.POST,detail_scope=self.job.identity(),attempts=3)
        self.b.provider.calls=[decide("wait","ad")]
        self.job.app=pub.APPS["xhs"](self.phone,{})
        with patch.object(self.job.app,"read_panel",return_value=base.scene("加载中")),\
             patch.object(self.job.app,"public_rows",return_value=[]),\
             self.assertRaisesRegex(pub.LinkError,"observe"):
            self.job.read()
        self.assertEqual(self.s["events"][-1]["action"],"wait")
        self.assertFalse(self.radio.ops)

    @skipUnless(os.name=="nt","Windows protection APIs")
    def test_model_and_cast_windows_calls_in_one_worker_and_parallel(self):
        def temporary(index):
            value=("fixture-%d"%index).encode()
            saved=model.dpapi(value,"mock")
            token=transport._dpapi(value,b"test-device",seal=True)
            self.assertEqual(model.dpapi(saved,"mock",decrypt=True),value)
            self.assertEqual(transport._dpapi(token,b"test-device",seal=False),value)
        temporary(0)
        with ThreadPoolExecutor(4) as pool:list(pool.map(temporary,range(1,13)))


class Counterexamples(Case):
    def test_no_resume_on_user_text_ambiguous_rows_or_unconfirmed_gesture(self):
        tree=returned(self)
        field=tree.find("node")[1]
        for change in ({"showing-hint-text":"false"},{"password":"true"},{"clickable":"false"},
                       {"resource-id":"pkg:id/comment"},{"bounds":"[130,680][720,830]"}):
            with patch.dict(field.attrib,change):
                self.assertIsNone(pub.hid_navigation.returned_search_row(self.phone,tree,base.XHS))
        for change in (dict(events=[]),dict(events=self.s["events"][:-1]),dict(result_page=2),
                       dict(issued_round=2),dict(restarted_round=1),dict(post=base.POST),
                       dict(candidates=[base.POST]),dict(flight="tap"),dict(stage="read")):
            with patch.dict(self.s,change):
                self.assertFalse(self.job.returned_search(tree,self.job.identity()))
        tree.find("node").append(ET.fromstring(ET.tostring(field)))
        self.assertIsNone(pub.hid_navigation.returned_search_row(self.phone,tree,base.XHS))
        self.assertFalse(self.radio.ops or self.b.provider.requests)

    def test_visual_edge_moves_or_appears_over_a_different_task(self):
        frame=pub.replace(self.frame,fold_query=setup.NEW,sheet_edge=1720)
        for change in (dict(stage="read"),dict(post=base.POST),dict(keyword=setup.OLD),dict(flight="tap")):
            with patch.dict(self.s,change):
                self.assertNotIn("edge_back",pub.obstacles.options(self.s,frame)["actions"])
        pub.vision.observe.side_effect=[frame,pub.replace(frame,sheet_edge=1620)]
        self.flow(decide("edge_back"),tree=ET.fromstring("<hierarchy/>"))
        self.assertFalse(self.radio.ops)
        self.assertEqual(self.s["events"][-1]["event"],"obstacle_changed")

    def test_footer_without_visible_matching_search_or_unique_button_is_not_actionable(self):
        for rows in (ROWS[1:],ROWS[:1]+ROWS[2:],ROWS+ROWS[2:],ROWS+ROWS[:1],
                     ROWS+[("发送",(803,1740))],ROWS[:2]+[("收起并提交",(817,1740))],
                     ROWS[:2]+[("确认收起",(817,1740))],ROWS[:2]+[("^收起并登录",(817,1740))],
                     ROWS[:2]+[("收起",(817,2330))],[(setup.OLD,(390,148))]+ROWS[1:]):
            self.assertIsNone(vision._fold_target(rows,1080,2400,setup.NEW))
        self.assertIsNone(vision._fold_target(ROWS,1080,2400,""))

    def test_header_change_after_choice_cannot_land_on_underlying_result(self):
        frame=pub.replace(self.frame,controls=(ROWS[-1],),fold_query=setup.NEW,sheet_edge=1800)
        pub.vision.observe.side_effect=[frame,pub.replace(frame,controls=())]
        self.flow(decide("收起"),tree=ET.fromstring("<hierarchy/>"))
        self.assertEqual(self.s["events"][-1]["event"],"obstacle_changed")
        self.assertFalse(self.radio.ops)

    def test_missing_clickability_never_makes_a_draft_actionable(self):
        for key,value in (("text","手写草稿"),("focused","false"),("clickable","false"),
                          ("resource-id","pkg:id/user_edit"),("content-desc","发送")):
            t=setup.toolbar(word="")
            f=t.find("node")[1]
            del f.attrib["clickable"]
            f.set("resource-id","reader:id/et_search_kw")
            f.set(key,value)
            with self.assertRaises(pub.LayoutUnavailable):
                pub.hid_navigation.search_entry(t,base.XHS,base.DISPLAY)
        self.assertFalse(self.radio.ops)
