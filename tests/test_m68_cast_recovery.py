"""Motion telemetry, lost windows and resumable public work. No attached phone."""
from pathlib import Path
from xml.etree import ElementTree as ET
from contextlib import nullcontext
from unittest.mock import patch
import json
import tomllib

from phoneflow.assistant import hid_setup, public_evidence as ev, public_review as pub
from phoneflow.device import hid_calibration as cal, hid_control as hid, ble_navigation as ble
from phoneflow.device.commands import PhoneCallActive,PhoneOwnerActive
from tests import test_m67_cast as prior, test_m56_public as research


def viewer(phone,feed,scale=(935,2064)):
    feed.board.update(hover_x=-1,hover_y=-1)
    feed.state.update(package="",activity="")
    operations=[]
    def move(ops,verify):
        if not verify():raise ble.LinkError("foreground_changed")
        op,=ops
        assert op.name=="point"
        operations.append(op.name)
        x,y,dx,dy,ms,rate,_=map(int,op.payload.split(","))
        assert (dx,dy,ms)==(0,0,0) and (rate in cal.CORNER_RATES or rate==11)
        def pixel(v,d,n):
            return round((v if v>=0 else n+1+v)*(d-1)/n)
        gains=scale if rate!=11 else (410,904)
        feed.board.update(hover=feed.board["hover"]+1,hover_x=pixel(x,1080,gains[0]),
                          hover_y=pixel(y,2400,gains[1]))
        return [{"sequence":len(operations)}]
    phone.hid._send_batch=move
    return operations


def measured(reports):
    p,f,r=prior.handset()
    f.state.update(pointer_meter=True)
    p.hid.link["pointer"].update(step=98,travel_x=1079,travel_y=2399,coarse_x=410,coarse_y=904)
    r.s.update(ext=1,corners=1,rapid=1,guided=1)
    p.hid.target(prior.XHS)
    token=0
    original=f.metadata
    def meta(cmd,control):
        nonlocal token
        if not cmd.startswith("HOVER "):return original(cmd,control)
        f.calls.append(cmd)
        _,pkg,num=cmd.split()
        assert pkg==prior.XHS
        if num=="0":
            token+=1
            return dict(id=token)
        assert int(num)==token
        return dict(id=token)|reports.pop(0)
    f.metadata=meta
    return p,f,r


def textured(y,reverse=False):
    w,h=240,450
    buf=bytearray(w*h*4)
    for j in range(68,160):
        for i in range(200):
            c=(3*i+j)%255
            p=4*((y+j)*w+i+20)
            buf[p:p+3]=bytes([255-c if reverse else c])*3
    return ev.photo_mark(w,h,buf,(20,y,220,y+160))


def panel_nodes():
    return [ET.Element("node",{"text":text,"bounds":box,"clickable":"true","enabled":"true"})
            for text,box in (("评论 2.9万","[48,971][260,1028]"),("放大评论区","[816,820][936,940]"),
                             ("关闭","[948,820][1068,940]"))]


class Product(prior.Offline):
    def test_all_reported_rows_can_finish_without_scrolling_at_the_bottom(self):
        j=research.Job("test_human_and_existing_editor_are_never_overwritten")
        j.setUp()
        self.addCleanup(j.doCleanups)
        j.s.update(stage="read",page=1,post=research.POST,total=3)
        j.job.consume([dict(id=k,text=k,post_ref=research.POST["ref"]) for k in ("A","B","C")])
        self.assertEqual((j.s["stage"],j.s["completed_pages"],len(j.s["comments"])),("draft",1,3))
        self.assertFalse(j.radio.ops)

    def test_cast_wheel_renews_tree_without_an_extra_snapshot_or_press(self):
        p,f,r=measured([{}])
        with patch.object(ble,"bound_link",return_value=nullcontext(r)):
            p.hid.scroll_content()
        self.assertEqual([i[0] for i in r.ops],["point","wheel"])
        p.layout()
        self.assertEqual([i.split()[0] for i in f.calls if i.startswith(("TREE","HOVER","PNG"))],
                         ["HOVER","HOVER","TREE"])
        self.assertEqual(p.control.metrics["cast_window_refreshes"],1)

    def test_old_panel_prefers_named_close_beside_header(self):
        d=cal.Display(1080,2400,940,2100,5)
        self.assertEqual(pub.vision.comment_close(panel_nodes(),d),(1008,880))

    def test_unchanged_launcher_uses_one_longer_stroke(self):
        p,f,r=measured([])
        prior.desktop(f,3)
        p.state(fresh=True)
        def move(ops,*,_origin):
            self.assertEqual(_origin,p.home())
            self.assertTrue(ops[0].guided)
            r.ops.append((ops[0].name,ops[0].payload))
            if len(r.ops)==2:prior.desktop(f)
        with patch.object(p.hid,"run",side_effect=move):
            p.hid.open_app(prior.XHS,launcher_only=True)
        self.assertEqual([i[0] for i in r.ops],["drag","drag","tap"])
        self.assertGreater(int(r.ops[1][1].split(",")[2]),int(r.ops[0][1].split(",")[2]))

    def test_split_press_on_cast_does_not_need_shell(self):
        p,f,r=measured([dict(x=522,y=1184)])
        with patch.object(ble,"bound_link",return_value=nullcontext(r)):
            p.hid.run((p.hid.display().gesture("tap",520,1200),))
        self.assertEqual([i[0] for i in r.ops],["point","tap"])
        self.assertTrue(r.ops[-1][1].endswith(",-2,16"))
        self.assertEqual(p.control.metrics["cast_hover_samples"],1)

    def test_calibration_uses_separate_rates_and_no_buttons(self):
        p,f,r=prior.handset()
        f.state.update(pointer_meter=True)
        ops=viewer(p,f)
        ptr,result=cal.viewer_fit(p,"local",guided=True)
        self.assertEqual(ops,["point"]*11)
        self.assertEqual((ptr["step"],result["presses"]),(98,0))
        self.assertAlmostEqual(ptr["coarse_y"],904,delta=3)
        self.assertAlmostEqual(ptr["travel_y"],2064,delta=5)

    def test_small_rate_bias_requires_a_complete_second_set(self):
        seen=[]
        def receiver(d,q):
            seen.append((d.travel_x,d.travel_y))
            return (q[0]+6,q[1]+12) if q==(399,888) and d.travel_x==1079 else q
        pointer,details=cal.fit_corners(1080,2400,receiver,pixel_first=True)
        self.assertEqual(details["attempts"][-1]["result"],"refined")
        self.assertEqual(len(seen),9)
        self.assertNotEqual(seen[0],seen[-1])
        self.assertEqual(pointer["error_x"],0)

    def test_native_cadence_is_qualified_at_five_real_targets(self):
        p,f,_=prior.handset()
        ops=viewer(p,f,(1079,2399))
        pointer,details=cal.viewer_fit(p,"local")
        self.assertEqual((pointer["step"],pointer["travel_x"],pointer["travel_y"]),(6,1079,2399))
        self.assertEqual((len(ops),details["max_error_px"]),(5,[0,0]))

    def test_panel_hover_replaces_only_own_pointer_and_drives_split_press(self):
        p,f,_=prior.handset()
        ops=viewer(p,f)
        raw,s=prior.config()
        ptr,result=cal.viewer_fit(p,"local")
        self.assertEqual(result["presses"],0)
        self.assertTrue(len(ops)>=8 and set(ops)=={"point"})
        self.assertEqual(ptr["step"],5)
        self.assertLessEqual(max(result["max_error_px"]),10)
        after=tomllib.loads(hid_setup.edited_config(raw,s["ble_navigation"],{"pointer":ptr}).decode())
        self.assertEqual(after["device"],s["device"])
        self.assertEqual(after["ble_navigation"],dict(s["ble_navigation"],pointer=ptr))
        tap=p.display(after["ble_navigation"]["pointer"]).gesture("tap",990,1460)
        self.assertEqual(tap.approach().name,"point")
        self.assertNotEqual(tap.approach().payload.split(",")[1],"549")

    def test_empty_foreground_recovers_once_without_a_click(self):
        p,f,r=prior.handset()
        f.state.update(package="",activity="")
        def resumed(delay):f.state.update(package=prior.XHS,activity=".Detail")
        p.control.pause=resumed
        self.assertEqual(p.foreground(),(prior.XHS,".Detail"))
        self.assertEqual(f.calls,["STATE","STATE"])
        self.assertEqual(p.control.metrics["cast_focus_recovered"],1)
        self.assertFalse(r.ops)

    def test_dark_headed_photo_and_child_merge_only_once(self):
        def rows(y,n):
            tokens=[ev.Token("甲",(),"text"),ev.Token("图",(),"photo",textured(y)),
                    ev.Token("乙",(),"text"),ev.Token("回复",(),"text")]
            return ev.linked_rows('[[1,0,2,0,"相机截图"],[3,4,0,1,""]]',tokens,research.POST,n)
        a=rows(250,1)
        self.assertEqual(len(a[0]["photo_mark"]),5)
        merged,dups=ev.merge(json.loads(json.dumps(a)),rows(120,2),research.POST,2)
        self.assertEqual((len(merged),dups),(2,2))
        self.assertEqual(merged[1]["parent_id"],a[0]["id"])


class Compatibility(prior.Offline):
    def test_masked_toolbar_offers_only_a_system_gesture_on_old_detail(self):
        j=research.Job("test_human_and_existing_editor_are_never_overwritten")
        j.setUp()
        self.addCleanup(j.doCleanups)
        j.s.update(stage="seek",keyword="new")
        tree=research.scene("")
        tree.find("node/node").attrib.update({"class":"android.widget.ImageView","clickable":"true",
                                               "bounds":"[45,144][75,198]"})
        j.provider.calls=[("ui.edge_back",{})]
        with j.job.device(),patch.object(j.p,"focused_component",return_value=(b"0",b".NoteDetailActivity")),\
                patch.object(j.p,"layout",return_value=tree),patch.object(j.p.hid,"display",return_value=research.DISPLAY),\
                patch.object(j.p.hid,"pointer") as move:
            j.p.cast_only=True
            j.p.foreground=lambda:(prior.XHS,".NoteDetailActivity")
            j.job.interrupt("LayoutUnavailable",tree=tree)
            self.assertEqual(move.call_args.args[:2],("drag",0))
            self.assertFalse(j.radio.ops)

    def test_retained_results_only_read_exact_focused_public_query(self):
        j=research.Job("test_human_and_existing_editor_are_never_overwritten")
        j.setUp()
        self.addCleanup(j.doCleanups)
        j.s.update(stage="field",keyword="公园")
        tree=research.search_card()
        field=ET.SubElement(tree.find("node"),"node",{"package":prior.XHS,"text":"公园",
             "class":"android.widget.EditText","bounds":"[180,99][760,231]","focused":"true",
             "showing-hint-text":"false"})
        j.provider.calls=[("review.results",{})]
        with j.job.device(),patch.object(j.p,"focused_component",return_value=(b"0",b".SearchResults")):
            for attr,value in (("text","他人输入"),("showing-hint-text","true"),("focused","false")):
                old=field.get(attr)
                field.set(attr,value)
                self.assertFalse(j.job.retained_results(tree))
                field.set(attr,old)
            j.p.cast_only=True
            j.p.foreground=lambda:(prior.XHS,".SearchResults")
            j.p.display=lambda profile:research.DISPLAY
            j.p.allow=lambda package:None
            order=[]
            j.p.renew_window=lambda package:order.append(("refresh",package))
            j.p.layout=lambda **kw:order.append(("read",prior.XHS)) or tree
            j.job.interrupt("retained_results")
            self.assertEqual(order,[("refresh",prior.XHS),("read",prior.XHS)])
            self.assertEqual(j.s["stage"],"choose")
            self.assertFalse(j.radio.ops)

    def test_navigation_edge_and_reposition_stay_separate(self):
        p,f,r=measured([dict(x=650,y=1195),dict(x=524,y=1196)])
        d=p.hid.display()
        self.assertFalse(d.gesture("drag",540,2399,end=(540,1450),ms=320).guided)
        self.assertEqual(d.gesture("drag",540,2399,end=(540,1450),ms=320).payload.split(",")[1],"904")
        with patch.object(ble,"bound_link",return_value=nullcontext(r)):
            p.hid.run((d.gesture("drag",520,1200,end=(520,480),ms=300),))
        self.assertEqual([i[0] for i in r.ops],["point","point","drag"])
        self.assertEqual(p.control.metrics["cast_hover_samples"],2)

    def test_pixel_mode_is_optional_and_does_not_assume_any_model(self):
        rates=[]
        def measure(d,point):
            rates.append(d.step)
            return point if d.step!=6 else (point[0]+15,point[1])
        pointer,_=cal.fit_corners(1080,2400,measure,pixel_first=True)
        self.assertEqual(rates[0],6)
        self.assertNotEqual(pointer["step"],6)

    def test_older_viewer_requires_original_neutral_surface(self):
        p,f,r=prior.handset()
        self.assertIsNone(cal.viewer_fit(p,"local"))
        with self.assertRaisesRegex(ble.LinkError,"calibration_surface_changed"):
            hid_setup._calibrate(p,self.work,viewer_address="local")
        self.assertFalse(r.ops)

    def test_two_phones_measure_their_own_gains(self):
        values=[]
        for i,scale in enumerate(((935,2064),(1280,2740)),1):
            p,f,_=prior.handset(i)
            viewer(p,f,scale)
            ptr,_=cal.viewer_fit(p,"local")
            self.assertAlmostEqual(ptr["travel_x"],scale[0],delta=6)
            self.assertAlmostEqual(ptr["travel_y"],scale[1],delta=12)
            values.append(ptr)
        self.assertNotEqual(*values)

    def test_atomic_rename_contention_retries_only_the_file(self):
        path=self.work/"t.json"
        original=Path.replace
        calls=[]
        def rename(temp,dest):
            calls.append(temp)
            if len(calls)==1:raise PermissionError()
            return original(temp,dest)
        state=dict(stage="read",page=2,flight=None,sent=0)
        with patch.object(Path,"replace",rename):pub.save(path,state)
        self.assertEqual(len(calls),2)
        self.assertEqual(calls[0],calls[1])
        self.assertEqual(json.loads(path.read_text()),state)

    def test_blank_lease_releases_without_discarding_work(self):
        job=research.Job("test_human_and_existing_editor_are_never_overwritten")
        job.setUp()
        self.addCleanup(job.doCleanups)
        job.s.update(stage="read",page=2,post=research.POST,comments=[{"id":"a"}])
        with job.job.device(),patch.object(pub.obs,"foreground",return_value=None):
            job.p.cast_only=True
            with self.assertRaisesRegex(ble.LinkError,"observe"):job.job._launch(rejoining=True)
        self.assertEqual((job.s["stage"],job.s["page"],job.s["comments"]),( "read",2,[{"id":"a"}]))
        self.assertFalse(job.radio.ops)


class Counterexamples(prior.Offline):
    def test_invisible_neighbours_cannot_supply_a_second_caption_or_panel(self):
        from phoneflow.adapters import douyin_ui
        p,f,_=prior.handset(package=prior.DY)
        pkg=prior.DY
        tree=ET.fromstring(f'<hierarchy><node package="{pkg}" bounds="[0,0][1080,2400]"/></hierarchy>')
        for name,shown,y in (("before","false",-700),("real","true",1358),("after","false",3620)):
            group=ET.SubElement(tree.find("node"),"node",{"package":pkg,"visible-to-user":shown})
            for field,word,l,r in (("title","@"+name,36,355),("desc",name,36,801),("count","评论111，按钮",900,1080)):
                ET.SubElement(group,"node",{"package":pkg,"resource-id":"test:id/"+field,"content-desc":word,
                     "clickable":"true","bounds":f"[{l},{y}][{r},{min(y+200,2253)}]"})
        f.panel=ET.tostring(tree,encoding="utf-8")
        detail,button=douyin_ui.feed(p.layout())
        self.assertEqual((detail["title"],detail["author_name"],button),("real","real",(990,1458)))
        self.assertEqual(f.calls.count("TREE "+pkg),1)

    def test_scroll_refresh_never_follows_another_app(self):
        p,f,r=measured([])
        p._scroll_owner=prior.XHS
        prior.desktop(f)
        p.state(fresh=True)
        with self.assertRaises(pub.LayoutUnavailable):p.layout()
        self.assertFalse(any(cmd.startswith("HOVER") for cmd in f.calls))
        self.assertFalse(r.ops)

    def test_no_ambiguous_or_unrelated_close(self):
        d=cal.Display(1080,2400,940,2100,5)
        nodes=panel_nodes()
        self.assertIsNone(pub.vision.comment_close(nodes[:2],d))
        self.assertIsNone(pub.vision.comment_close(nodes[1:],d))
        second=panel_nodes()[-1]
        second.set("bounds","[840,940][960,1060]")
        self.assertIsNone(pub.vision.comment_close(nodes+[second],d))
        nodes[2].set("bounds","[948,416][1068,522]")
        self.assertIsNone(pub.vision.comment_close(nodes,d))

    def test_duplicate_only_scroll_stops_without_claiming_another_screen(self):
        j=research.Job("test_human_and_existing_editor_are_never_overwritten")
        j.setUp()
        self.addCleanup(j.doCleanups)
        rows=[dict(id=k,post_ref=research.POST["ref"],text=k) for k in ("A","B")]
        j.s.update(stage="read",page=2,post=research.POST,completed_pages=1,comments=rows)
        with j.job.device():
            j.p.cast_only=True
            j.job.consume(rows)
            self.assertEqual((j.s["stage"],j.s["page"]),("scroll",2))
            j.job.consume(rows)
            self.assertEqual((j.s["stage"],j.s["completed_pages"]),("draft",1))

    def test_wrong_token_or_malformed_hit_never_presses(self):
        for report in ({},{"id":True,"x":520,"y":1200},{"id":7,"x":520,"y":1200},
                       {"x":True,"y":1200},{"x":1080,"y":1200},{"x":220,"y":2300}):
            p,f,r=measured([report])
            with patch.object(ble,"bound_link",return_value=nullcontext(r)),self.assertRaises(
                    (hid.HidUnavailable,ble.LinkError)):
                p.hid.run((p.hid.display().gesture("tap",520,1200),))
            self.assertEqual([i[0] for i in r.ops],["point"])

    def test_reject_loss_of_focus_during_native_qualification(self):
        def lost(*args):raise hid.HidUnavailable("calibration_surface_changed")
        with self.assertRaisesRegex(hid.HidUnavailable,"calibration_surface_changed"):
            cal.fit_corners(1080,2400,lost,pixel_first=True)

    def test_unissued_move_cannot_claim_another_hover_event(self):
        p,f,_=prior.handset()
        viewer(p,f)
        def unrelated(ops,verify):
            f.board.update(hover=2,hover_x=90,hover_y=89)
            self.assertFalse(verify())
            return []
        p.hid._send_batch=unrelated
        with self.assertRaisesRegex(hid.HidUnavailable,"calibration_stale"):cal.viewer_fit(p,"local")

    def test_stale_wrong_source_or_left_panel_cannot_calibrate(self):
        for change in ({"hover":0},{"hover":-1},{"hover_x":True},{"hover_y":2400},{"mouse":False}):
            p,f,_=prior.handset()
            ops=viewer(p,f)
            p.control.pause=lambda delay:f.board.update(change)
            with self.assertRaises(hid.HidUnavailable):cal.viewer_fit(p,"local")
            self.assertEqual(ops,["point"])

    def test_foreground_never_reuses_last_name_after_handoff(self):
        for change,error in (({"human":True},PhoneOwnerActive),({"call":True},PhoneCallActive),
                             ({"locked":True},None),({"package":"other.app","activity":".News"},None),
                             ({},None)):
            p,f,r=prior.handset()
            f.state.update(package="",activity="")
            p.control.pause=lambda delay:f.state.update(change)
            if error:
                with self.assertRaises(error):p.foreground()
            else:self.assertIsNone(p.foreground())
            self.assertEqual(f.calls,["STATE","STATE"])
            self.assertFalse(r.ops)

    def test_different_pictures_and_bands_do_not_merge(self):
        one=textured(240)
        self.assertFalse(ev.matching_photos(one,textured(90,True)))
        self.assertFalse(ev.matching_photos(one,one[:4]))
        self.assertFalse(ev.matching_photos(one,(*one[:4],2)))

    def test_persistent_file_block_preserves_last_checkpoint(self):
        path=self.work/"t.json"
        path.write_text("previous")
        with patch.object(Path,"replace",side_effect=PermissionError()) as replace:
            with self.assertRaises(PermissionError):pub.save(path,{"flight":"press"})
        self.assertEqual(replace.call_count,4)
        self.assertEqual(path.read_text(),"previous")
        self.assertFalse(list(self.work.glob("*.new")))
