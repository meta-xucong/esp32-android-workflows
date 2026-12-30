"""Real host and BLE paths, simulated screens for result reordering."""
from copy import deepcopy
from unittest.mock import patch
from xml.etree import ElementTree as ET

from phoneflow.assistant import public_relocation as locate
from phoneflow.assistant import public_review as pub
from phoneflow.adapters.cards import exact, identities
from tests.test_public_obstacles import Case
from tests import test_m56_public as base, test_m57_public as batch, test_m69_public_search as search


OPEN=("review.relocate",{})
NEXT=("review.look_next",{})
PREV=("review.look_previous",{})
SORT=("review.restore_sort",{})
TITLE="这场雨过后天空怎么拍？试试这个角度 #摄影 #风景 #雨后云霞"


def caption(text=TITLE,who="作者",date="2026-01-08"):
    return dict(title=text,author_name=who,published=date,platform="xhs",
                **identities("xhs",who,text,24))


def grid(*,other=False,order="综合",word=search.NEW,move=0,source=None):
    tree=search.toolbar(word=word)
    row=tree.find("node")
    row[1].attrib.update({"class":"android.widget.TextView","focused":"false"})
    for name,x in (("综合",48),("最新",204)):
        box=f"[{x},360][{x+132},492]"
        child={"selected":"true" if order==name else "false","bounds":box,"package":base.XHS}
        button=ET.SubElement(row,"node",{"class":"android.widget.Button","clickable":"true",
                                      "enabled":"true","bounds":box,"package":base.XHS})
        inner=ET.SubElement(button,"node",{"class":"android.widget.LinearLayout",**child})
        ET.SubElement(inner,"node",{"class":"android.widget.TextView","text":name,**child})
    if source is None:source=base.search_card()
    for tile in source.find("node"):
        copy=deepcopy(tile)
        for node in copy.iter("node"):
            node.set("package",base.XHS)
            if other and node.get("text")=="作者":node.set("text","另一个作者")
            l,t,r,b=pub.bounds(node)
            node.set("bounds",f"[{l},{t+move}][{r},{b+move}]")
        row.append(copy)
    return tree


class Selected(Case):
    def setUp(self):
        super().setUp()
        self.job.app=pub.Xiaohongshu(self.phone,{})
        self.s.update(result_pages=3)
        self.phone.layout.return_value=grid()
        self.b.provider.calls=[batch.CHOOSE]
        self.job.step()
        self.job.step()
        self.assertEqual(self.s["stage"],"open")
        self.post=deepcopy(self.s["post"])
        self.s.update(stage="detail")
        self.phone.layout.reset_mock()
        self.b.provider.requests.clear()
    def recover_grid(self,tree,*commands):
        self.phone.layout.return_value=tree
        self.flow(*commands,tree=tree)
    def ops(self):
        return [op[0] for op in self.radio.ops]


class Product(Selected):
    def test_return_to_list_with_an_empty_projection_still_locates_the_original(self):
        self.phone.layout.return_value=grid(move=240)
        pub.vision.observe.side_effect=locate.EmptyCastFrame
        self.flow(OPEN,tree=grid())
        request=self.b.provider.requests[-1]
        self.assertEqual(request["context"]["trigger"],"selected_result_no_image")
        self.assertEqual({t["id"] for t in request["available_tools"]},{OPEN[0],search.WAIT[0]})
        self.assertFalse(request.get("last_result"))
        self.assertNotIn("obstacle",request["context"])
        self.assertEqual(self.ops(),["tap"])
        self.assertEqual(self.s["post"],self.post)
        self.assertTrue(self.s["relocated"])

    def test_single_and_double_rendering_keep_original_public_reference(self):
        old=caption(" ".join([TITLE.replace(" ","")]*2))
        short=caption(TITLE.replace("？","？ "))
        self.assertNotEqual(old["ref"],short["ref"])
        self.assertFalse(exact(short,old))
        post=self.s["post"]
        post.update(old)
        self.s.update(candidates=[post],result_origin=locate.anchor(self.s,post,self.job.identity()))
        display=grid()
        tile=display.find("node")[-1]
        tile[0].set("text",short["title"])
        ET.SubElement(tile,"node",package=base.XHS,text=short["published"],bounds="[790,1400][940,1490]")
        self.recover_grid(display,OPEN)
        self.assertEqual(self.ops(),["tap"])
        self.assertEqual(self.s["public_displayed"]["ref"],short["ref"])
        self.assertEqual(self.s["post"]["ref"],old["ref"])
        self.assertTrue(pub.Xiaohongshu.same_public_card(post,short))

    def test_worker_reorders_after_pick_and_keeps_same_draft_source(self):
        self.phone.layout.return_value=search.toolbar(word="")
        self.b.opts.result_pages=3
        original=pub.Review.step
        events=[]
        class Adapter(pub.Xiaohongshu):
            def public_panel(app,post,tree):
                if not any(pub.label(n)=="作品页" for n in tree.iter("node")):
                    raise pub.LayoutUnavailable
                return (861,1320),1
            def public_rows(app,post,tree):
                return [dict(post_ref=post["ref"],id="one",commenter_name="小黄",text="怎么拍")]
        def advance(job):
            s=job.state
            if s["stage"]=="results":self.phone.layout.return_value=grid()
            if s["stage"]=="open" and not events:
                events.append(deepcopy(s["post"]))
                self.phone.layout.return_value=grid(other=True)
            if s.get("finding"):
                self.phone.layout.return_value=grid(move=225)
            if s.get("relocated"):
                self.phone.layout.return_value=base.scene("作品页","作者","怎么拍")
            original(job)
        # A real scheduler tick, including NoteUnavailable, an independent
        # decision for each move, the original post and a single local draft.
        with patch.dict(pub.APPS,xhs=Adapter),patch.object(pub.Review,"step",advance):
            s=self.background(batch.CHOOSE,NEXT,OPEN,batch.DRAFT)
        self.assertEqual([s["post"]],events)
        self.assertEqual(len(s["comments"]),1)
        self.assertEqual(self.ops().count("wheel"),1)
        self.assertEqual([e["event"] for e in s["events"]].count("original_card"),1)

    def test_loading_an_existing_card_still_only_reads_once(self):
        self.s["stage"]="open"
        self.job.step()
        self.assertEqual(self.ops(),["tap"])
        self.assertEqual(self.phone.layout.call_count,1)
        self.assertFalse(self.b.provider.requests)

    def test_read_after_wheel_uses_original_only(self):
        self.recover_grid(grid(other=True),NEXT)
        self.assertEqual(self.ops(),["point","wheel"])
        self.phone.layout.return_value=grid(move=280)
        self.b.provider.calls=[OPEN]
        self.job.step()
        self.assertEqual(self.ops(),["point","wheel","tap"])
        self.assertEqual(self.s["post"],self.post)
        self.assertTrue(self.s["relocated"])
        self.assertNotIn("finding",self.s)
        self.assertEqual(self.s["stage"],"detail")

    def test_restore_initial_sort_then_find_the_post(self):
        self.recover_grid(grid(other=True,order="最新"),SORT)
        self.assertEqual(self.ops(),["tap"])
        self.assertEqual(self.b.provider.requests[-1]["context"]["previous_sort"],"综合")
        self.recover_grid(grid(),OPEN)
        self.assertEqual(self.ops(),["tap","tap"])
        self.assertEqual(self.s["post"],self.post)
        self.assertEqual(self.s["sent"],0)

    def test_refresh_after_model_uses_the_new_position(self):
        fresh=grid(move=350)
        self.phone.layout.return_value=fresh
        points=[]
        self.phone.tap=lambda *pt:points.append(pt)
        self.flow(OPEN,tree=grid())
        self.assertEqual(points,[self.job.app.alternate_card(fresh,self.post)])
        self.assertNotEqual(points,[self.job.app.alternate_card(grid(),self.post)])


class Compatibility(Selected):
    def test_empty_projection_is_distinct_from_an_invalid_frame(self):
        with patch.object(self.phone,"_read",return_value=b""):
            with self.assertRaises(locate.EmptyCastFrame):
                self.phone.capture(base.XHS)
        with patch.object(self.phone,"_read",return_value=b"bad"):
            with self.assertRaises(pub.LayoutUnavailable) as error:
                self.phone.capture(base.XHS)
            self.assertNotIsInstance(error.exception,locate.EmptyCastFrame)

    def test_tree_only_wait_keeps_the_same_pending_target(self):
        pub.vision.observe.side_effect=locate.EmptyCastFrame
        self.recover_grid(grid(),search.WAIT)
        self.assertFalse(self.ops())
        self.assertFalse(self.s.get("relocated"))
        self.assertEqual(self.s["post"],self.post)
        pub.vision.observe.side_effect=None
        self.recover_grid(grid(),OPEN)
        self.assertEqual(self.ops(),["tap"])

    def test_result_filter_is_scaled_and_platform_local(self):
        tree=grid()
        for n in tree.iter("node"):
            l,t,r,b=pub.bounds(n)
            n.set("bounds",f"[{l*2},{t*2}][{r*2},{b*2}]")
        self.assertEqual(self.job.app.result_sort(tree)[0],"综合")
        self.assertIsNone(pub.Douyin(self.phone,{}).result_sort(tree))
        self.assertFalse(pub.Douyin.same_public_card(caption(),caption(TITLE+" "+TITLE)))

    def test_link_drop_hands_off_the_same_post(self):
        self.s.update(stage="open")
        self.recover_grid(grid(other=True),PREV)
        state=pub.json.loads(self.job.path.read_text("utf8"))
        self.assertTrue(state["finding"])
        self.job.state=state
        self.phone.layout.return_value=grid()
        self.b.provider.calls=[OPEN]
        self.job.step()
        self.assertEqual(self.ops(),["point","wheel","tap"])
        self.assertEqual(state["post"],self.post)
        self.assertEqual(state["stage"],"detail")

    def test_inexact_sort_pair_is_not_restored(self):
        tree=grid(other=True,order="最新")
        tree.find("node")[4].set("clickable","false")
        self.recover_grid(tree,search.WAIT)
        self.assertNotIn(SORT[0],{t["id"] for t in self.b.provider.requests[-1]["available_tools"]})
        self.assertFalse(self.ops())

    def test_next_work_does_not_inherit_a_previous_recovery(self):
        self.s.update(posts=2,sort_restored=True,finding=True,list_moves=["x"],relocated=True)
        self.job.commit_work([])
        for key in ("pick_sort","result_origin","finding","list_moves","sort_restored","relocated"):
            self.assertNotIn(key,self.s)

    def test_previous_version_has_no_new_navigation_grant(self):
        self.s.pop("result_origin")
        self.recover_grid(grid(),OPEN)
        self.assertEqual(self.ops(),["tap"])
        self.assertNotIn(NEXT[0],{t["id"] for t in self.b.provider.requests[-1]["available_tools"]})


class Counterexamples(Selected):
    def test_no_image_cannot_move_or_restore_an_unrecognised_grid(self):
        pub.vision.observe.side_effect=locate.EmptyCastFrame
        for order in ("最新","综合"):
            with self.assertRaisesRegex(pub.LinkError,"observe"):
                self.recover_grid(grid(other=True,order=order),SORT)
        self.assertFalse(self.b.provider.requests)
        self.assertFalse(self.ops())

    def test_no_image_never_opens_a_changed_target(self):
        pub.vision.observe.side_effect=locate.EmptyCastFrame
        self.phone.layout.return_value=grid(other=True)
        self.flow(OPEN,tree=grid())
        self.assertFalse(self.ops())
        self.assertFalse(self.s.get("relocated"))
        self.assertEqual(self.s["events"][-1]["event"],"grid_changed")

    def test_tree_only_requires_the_exact_reference_even_after_inference(self):
        pub.vision.observe.side_effect=locate.EmptyCastFrame
        tool=locate.ai.RELOCATE
        changed={tool:((280,600),dict(self.post,ref="new"))}
        original={tool:((280,600),self.post)}
        with patch.object(locate,"inspect",return_value=(changed,{})):
            with self.assertRaisesRegex(pub.LinkError,"observe"):
                self.recover_grid(grid(),OPEN)
        self.assertFalse(self.b.provider.requests)
        with patch.object(locate,"inspect",side_effect=[(original,{}),(changed,{})]):
            with self.assertRaisesRegex(pub.LinkError,"scene_changed"):
                self.recover_grid(grid(),OPEN)
        self.assertFalse(self.ops())
        self.assertFalse(self.s.get("relocated"))

    def test_missing_foreground_or_corrupt_picture_does_not_enable_tree_only(self):
        pub.vision.observe.side_effect=pub.LayoutUnavailable
        with self.assertRaises(pub.LayoutUnavailable):
            self.recover_grid(grid(),OPEN)
        self.assertFalse(self.b.provider.requests)
        self.assertFalse(self.ops())

    def test_alias_requires_full_title_and_stable_author_and_date(self):
        original=caption(TITLE+" "+TITLE)
        for card in (caption(date=None),caption(date="昨天"),caption(date="2026-01-09"),
                     caption(who="别的作者"),caption(TITLE+"！"),caption(TITLE[:-1]),
                     caption(TITLE+TITLE),dict(caption(),ref="forged"),dict(caption(),platform="douyin")):
            self.assertFalse(self.job.app.same_public_card(card,original))
        for text in ("好看 #景色","今天天气好适合出门看花拍摄记录旅行中美好时刻的经验合集"):
            self.assertFalse(self.job.app.same_public_card(caption(text),caption(text+" "+text)))
        numbered=TITLE+" 10 0"
        self.assertFalse(self.job.app.same_public_card(caption(TITLE+" 100"),caption(numbered+" "+numbered)))

    def test_visual_sort_identical_control_not_an_authorization(self):
        before=grid(order="最新",other=True)
        self.recover_grid(before,SORT)
        self.recover_grid(before,search.WAIT)
        self.assertEqual(self.ops(),["tap"])
        self.assertNotIn(SORT[0],{t["id"] for t in self.b.provider.requests[-1]["available_tools"]})
        before.find("node")[4][0][0].set("text","确认")
        self.assertIsNone(self.job.app.result_sort(before))

    def test_query_changes_before_press(self):
        self.phone.layout.return_value=grid(word="另一搜索")
        with self.assertRaisesRegex(pub.LinkError,"scene_changed"):
            self.flow(OPEN,tree=grid())
        self.assertFalse(self.ops())

    def test_same_title_other_author_or_ad_or_occluded(self):
        ad=base.search_card()
        ET.SubElement(ad.find("node/node"),"node",text="广告",bounds="[800,510][951,581]")
        for tree in (grid(other=True),grid(source=ad),grid(source=base.search_card(blocking=True))):
            self.recover_grid(tree,search.WAIT)
            self.assertNotIn(OPEN[0],{t["id"] for t in self.b.provider.requests[-1]["available_tools"]})
        self.assertFalse(self.ops())

    def test_duplicate_full_identity_blocks(self):
        with self.assertRaisesRegex(pub.LinkError,"ambiguous_post"):
            self.recover_grid(grid(source=base.search_card(count=2)),OPEN)
        self.assertFalse(self.ops())

    def test_locked_target_or_owner_cannot_be_substituted(self):
        for edit in (dict(flight="tap"),dict(comments=[{}]),dict(keyword="另一个词"),dict(result_origin="x")):
            self.job.state={**self.s,**edit}
            with self.assertRaises(pub.LinkError):
                locate.inspect(self.job,grid(),self.job.identity())
        self.job.state=self.s
        with self.assertRaises(pub.LinkError):locate.inspect(self.job,grid(),"other")
        self.assertFalse(self.ops())

    def test_identical_grid_no_second_scroll_or_unknown_press(self):
        self.recover_grid(grid(other=True),NEXT)
        self.recover_grid(grid(other=True),search.WAIT)
        offered={t["id"] for t in self.b.provider.requests[-1]["available_tools"]}
        self.assertFalse(offered & {OPEN[0],NEXT[0],PREV[0]})
        self.recover_grid(grid(),OPEN)
        with self.assertRaisesRegex(pub.LinkError,"recovery_limit"):self.recover_grid(grid(),OPEN)
        self.assertEqual(self.ops(),["point","wheel","tap"])

    def test_equal_sort_chips_need_current_bounds_and_prior_origin(self):
        before=grid(order="最新",other=True)
        fresh=deepcopy(before)
        fresh.find("node")[4].set("bounds","[12,362][182,494]")
        self.phone.layout.return_value=fresh
        self.flow(SORT,tree=before)
        self.assertFalse(self.ops())
        self.assertEqual(self.s["events"][-1]["event"],"grid_changed")
