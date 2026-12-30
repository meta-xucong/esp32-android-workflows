"""Read-only, identity-bound visual recovery when the viewer loses its layer."""
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from phoneflow.assistant import public_sheet as sheet
from phoneflow.device import usb_return as usb, cast, cast_transport
from phoneflow.device.hid_progress import digest


def patches(w=360,h=800,*,dark=False,quick=False):
    data=bytearray((b"\x10" if dark else b"\xfc")*(w*h*4))
    radius=round(w*.02)
    def block(x,y):
        for j in range(y-radius,y+radius):
            for i in range(x-radius,x+radius):
                n=4*(w*j+i)
                data[n:n+3]=bytes([64,140,233])
    block(round(.09*w),round(.42*h))
    block(round(.19*w),round(.90*h))
    if not quick:block(round(.19*w),round(.46*h))
    words=[("A",(round(.25*w),round(.426*h))),("B",(round(.32*w),round(.49*h)))]
    return sheet.ev.inline_images(w,h,data,words)


def gallery(w=360,flat=False,left=.17):
    h=round(w*2.2)
    data=bytearray(w*h*4)
    def paint(x,y,width,height,texture=False):
        n=round(width*w)
        row=b"".join(bytes([65,110,245,255] if not texture or int(9*i/n)%2
                           else [22,5,140,255]) for i in range(n))
        for j in range(round(y*h),round(y*h+height*w)):
            at=4*(w*j+round(x*w))
            data[at:at+4*n]=row
    paint(left,.45,.445,.334,not flat)
    paint(.17,.68,.07,.07)
    paint(.51,.69,.032,.032)
    words=[(text,(round(x*w),round(y*h))) for text,x,y in
           (("author",.25,.43),("watermark",.3,.59),("time",.35,.62),
            ("replying",.35,.695),("body",.32,.73))]
    return sheet.ev.inline_images(w,h,data,words)


class Scene(TestCase):
    def setUp(self):
        self.app=usb.human_priority.APPS["xhs"]
        self.activity="org.example.DetailActivity"
        self.raw=(f"mCurrentFocus=Window{{ab1 u0 {self.app}/{self.activity}}}\n"
                  "Window #1 Window{ab1}\n  fl=DIM_BEHIND\n").encode()
        self.v=dict(awake=True,locked=False,human=False,primary=True,ime_top=0,package="",activity="",
                    focus_gap="missing_source",touch=45,width=1080,height=2400,rotation=0)
        self.port=Mock()
        def read(args,_):
            if args==("shell","dumpsys window"):return NS(output=self.raw)
            if args==("exec-out","screencap","-p"):return NS(output=b"image")
            self.fail("unexpected USB command")
        self.port.run.side_effect=read
        p=self.p=Mock(cast_only=True,owner_package=None,owner_stamp=9)
        p.owner_state.was_human.return_value=False
        p.state.return_value=self.v
        p.control.remaining.return_value=7
        s=self.s=dict(stage="read",page=1,pages=2,flight=None,post=dict(ref="original",title="t",author_name="a"),
                      detail_scope=digest(["0",self.activity,9]))
        s["panel_anchor"]=sheet.anchor(s,45)
        self.job=Mock(state=s,phone=p,scheduled=True,package=self.app)
        self.job.ask.return_value=("review.read",{},[dict(text="comment")])
        def decode(png,budget,words,regions):
            words.append(("comment",(320,1450)))
            return (1080,2400),b"jpg",(),()
        for m in (patch.dict(usb.os.environ,PHONEFLOW_CAST_ONLY="0",PHONEFLOW_USB_COMMENT_VIEW="1",
                             PHONEFLOW_USB_REQUEST_VIEW="0"),patch.object(usb,"bind",return_value=self.port),
                  patch.object(sheet.vision,"_pixels",side_effect=decode)):
            m.start()
            self.addCleanup(m.stop)

    def blocked(self):
        with self.assertRaises(sheet.LinkError):sheet.recover(self.job)
        self.job.consume.assert_not_called()
        self.p.hid.run.assert_not_called()

    def cast_sheet(self):
        self.v.update(public_sheet=dict(app=self.app,activity=self.activity,base=12,front=14,generation=30))
        self.s["panel_window"]=12
        self.p.sheet_scope=lambda app,base:cast.CastPhone.sheet_scope(self.p,app,base)


class Product(Scene):
    def test_same_job_handoff_before_any_disconnect(self):
        from phoneflow.assistant.public_review import Review,LayoutUnavailable
        self.cast_sheet()
        self.v.update(comment_list_scope=1)
        self.v["public_sheet"].update(list_top=945,list_bottom=2256)
        self.job.recover_result_entry.return_value=False
        self.job.step.side_effect=LayoutUnavailable()
        Review.guarded_step(self.job)
        self.job.consume.assert_called_once_with([dict(text="comment")],visible_only=True)
        self.p._read.assert_called_once_with("SHEET "+self.app)
        self.assertEqual(self.job.ask.call_args.kwargs["frame"].scope[-1],(12,14,30,945,2256))
        self.p.hid.run.assert_not_called()
        usb.bind.assert_not_called()

    def test_wide_textured_photo_between_author_and_timestamp(self):
        for w in (360,720,1080):
            (l,t,r,b),=gallery(w)
            self.assertGreater((r-l)/w,.42)
            self.assertLess((b-t)/w,.36)

    def test_decision_wait_reads_new_fragments_once_when_loaded(self):
        self.job.ask.return_value=("ui.wait",{},None)
        self.blocked()
        self.s["sheet_wait"]["after"]=0
        def loaded(png,budget,words,regions):
            words.append(("comment",(320,1450)))
            regions[(180,1088,668,1456)]=()
            return (1080,2400),b"jpg",(),()
        sheet.vision._pixels.side_effect=loaded
        self.job.ask.return_value=("review.read",{},[dict(image=True)])
        self.assertTrue(sheet.recover(self.job))
        self.assertEqual(self.job.ask.call_count,2)
        self.job.consume.assert_called_once_with([dict(image=True)],visible_only=True)
        self.p.hid.run.assert_not_called()

    def test_visual_comment_has_an_id_with_no_ocr_body(self):
        rect,=patches()
        tokens=sheet.ev.numbered_images([],[(rect,())])
        items=sheet.ev.linked_rows('[[0,0,1,0,"表情"]]',tokens,self.s["post"],1)
        self.assertTrue(items[0]["image"])
        self.assertFalse(items[0]["text"])
        self.assertEqual(items[0]["post_ref"],"original")
        self.assertEqual(sheet.ev.numbered_images(tokens,[(rect,())]),tokens)

    def test_new_viewer_reads_without_usb_or_general_activity(self):
        self.cast_sheet()
        usb.os.environ["PHONEFLOW_CAST_ONLY"]="1"
        self.assertTrue(sheet.recover(self.job))
        self.p._read.assert_called_once_with("SHEET "+self.app)
        self.assertTrue(cast_transport.READ.fullmatch("SHEET "+self.app))
        usb.bind.assert_not_called()
        self.assertEqual(self.v["package"],"")
        self.assertEqual(self.job.trace.call_args.kwargs["observer"],"cast_sheet")

    def test_recovers_only_rows_with_no_phone_actions(self):
        self.assertTrue(sheet.recover(self.job))
        self.job.consume.assert_called_once_with([dict(text="comment")],visible_only=True)
        self.assertEqual([t.name for t in self.job.ask.call_args.args[0]],["review.read","ui.wait"])
        self.assertEqual(self.job.ask.call_args.kwargs["frame"].controls,())
        self.assertEqual(sum(c.args[0][0]=="exec-out" for c in self.port.run.call_args_list),1)
        self.p.hid.run.assert_not_called()


class Compatibility(Scene):
    def test_paired_old_sheet_and_new_masked_scope(self):
        self.cast_sheet()
        old=self.p.sheet_scope(self.app,12)
        self.v.update(comment_list_scope=1)
        self.assertEqual(old,self.p.sheet_scope(self.app,12))
        self.v["public_sheet"].update(list_top=945,list_bottom=2256)
        self.assertNotEqual(old,self.p.sheet_scope(self.app,12))

    def test_migrate_previous_unread_wait_only_once(self):
        self.s.update(sheet_attempt=self.s["panel_anchor"],completed_pages=0,
                      events=[dict(stage="read",event="comment_window"),
                              dict(stage="read",event="interruption",reason="observe")])
        self.job.ask.return_value=("ui.wait",{},None)
        self.blocked()
        self.blocked()
        self.job.ask.assert_called_once()

    def test_no_model_on_unchanged_fragments_after_delay(self):
        self.job.ask.return_value=("ui.wait",{},None)
        self.blocked()
        self.s["sheet_wait"]["after"]=0
        self.blocked()
        self.blocked()
        self.job.ask.assert_called_once()
        self.assertEqual(sheet.vision._pixels.call_count,2)

    def test_light_and_dark_high_resolution_comments(self):
        for w,h in [(320,690),(720,1600),(1080,2400)]:
            for dark in [True,False]:self.assertEqual(len(patches(w,h,dark=dark)),1)

    def test_declined_frame_does_not_spin_or_issue_commands(self):
        self.job.ask.return_value=("ui.wait",{},None)
        self.blocked()
        self.blocked()
        self.job.ask.assert_called_once()

    def test_orphan_sheet_never_scrolls_without_focus(self):
        from phoneflow.assistant import public_review as review
        self.s.update(comments=[],total=20,completed_pages=0,duplicates=0)
        row=dict(text="comment",commenter_name="a",id="r",post_ref="original",screen=1,depth=0)
        review.Review.consume(self.job,[row],visible_only=True)
        self.assertEqual(self.job.advance.call_args.args,("draft",))
        self.assertEqual(self.job.advance.call_args.kwargs["completed_pages"],1)
        self.assertEqual(self.s["total"],20)

    def test_missing_window_on_older_checkpoint_cannot_borrow_current_one(self):
        self.cast_sheet()
        self.s.pop("panel_window")
        self.blocked()
        usb.bind.assert_not_called()

    def test_normal_cast_or_old_plan_skips_usb(self):
        self.v["package"]=self.app
        self.assertFalse(sheet.recover(self.job))
        self.v["package"]=""
        self.s.pop("panel_anchor")
        self.assertFalse(sheet.recover(self.job))
        usb.bind.assert_not_called()

    def test_cast_only_keeps_progress_without_probing_usb(self):
        usb.os.environ["PHONEFLOW_CAST_ONLY"]="1"
        self.blocked()
        usb.bind.assert_not_called()

    def test_camera_scope_is_not_enabled_or_interchangeable(self):
        self.assertFalse(usb.enabled())
        with self.assertRaises(sheet.LinkError):usb.scope(self.p,self.app,self.port)
        usb.os.environ["PHONEFLOW_USB_REQUEST_VIEW"]="1"
        with self.assertRaises(sheet.LinkError):usb.scope(self.p,self.app,self.port)


class Counterexamples(Scene):
    def test_bad_or_changing_list_bounds_are_not_a_proof(self):
        self.cast_sheet()
        proof=self.v["public_sheet"]
        proof.update(list_top=945,list_bottom=2256)
        self.blocked()
        self.v["comment_list_scope"]=1
        for update in [dict(list_top=True),dict(list_top=0),dict(list_bottom=999),
                       dict(list_bottom=2401),dict(list_top=None),dict(list_top=2350)]:
            with patch.dict(proof,update):self.blocked()
        self.p._read.assert_not_called()
        def changed(command):
            proof["list_bottom"]-=30
            return b"image"
        self.p._read.side_effect=changed
        self.blocked()
        self.job.ask.assert_not_called()
        usb.bind.assert_not_called()

    def test_clipped_flat_and_name_line_icons_are_not_photo_answers(self):
        self.assertFalse(gallery(flat=True))
        self.assertFalse(gallery(left=.08))

    def test_new_panel_after_wait_cannot_reuse_the_observation(self):
        self.job.ask.return_value=("ui.wait",{},None)
        self.blocked()
        self.s["sheet_wait"]["after"]=0
        self.raw=self.raw.replace(b"ab1",b"ac2")
        self.blocked()
        self.job.ask.assert_called_once()
        sheet.vision._pixels.assert_called_once()

    def test_legacy_without_wait_or_with_committed_rows_cannot_retry(self):
        self.s.update(sheet_attempt=self.s["panel_anchor"],completed_pages=0,
                      events=[dict(stage="read",event="comment_window"),
                              dict(stage="read",event="interruption",reason="offline")])
        self.blocked()
        self.s["events"][-1]["reason"]="observe"
        self.s["comments"]=[dict(text="already read")]
        self.blocked()
        self.job.ask.assert_not_called()
        self.port.run.assert_not_called()

    def test_avatar_controls_blank_and_corrupt_frame_are_not_comments(self):
        self.assertFalse(patches(quick=True))
        self.assertFalse(sheet.ev.inline_images(360,800,b"bad",[("a",(10,40))]))
        self.assertFalse(sheet.ev.inline_images(360,800,bytes(360*800*4),[("a",(10,40))]))

    def test_invalid_cast_proof_does_not_downgrade_to_usb(self):
        self.cast_sheet()
        for update in [dict(base=13),dict(front=12),dict(app="another"),dict(generation=True),
                       dict(activity="com.example.LoginActivity"),dict(activity=self.activity+"Other")]:
            with patch.dict(self.v["public_sheet"],update):self.blocked()
        self.p._read.assert_not_called()
        usb.bind.assert_not_called()
        self.assertFalse(cast_transport.READ.fullmatch("SHEET "+self.app+"\nTREE "+self.app))

    def test_changed_cast_panel_during_capture_discarded_before_model(self):
        self.cast_sheet()
        def change(command):
            self.v["public_sheet"]["generation"]+=1
            return b"image"
        self.p._read.side_effect=change
        self.blocked()
        self.job.ask.assert_not_called()

    def test_new_touch_other_post_or_old_owner_is_not_read(self):
        self.v["touch"]+=1
        self.blocked()
        self.v["touch"]-=1
        self.s["post"]["ref"]="other"
        self.blocked()
        self.s["post"]["ref"]="original"
        self.p.owner_stamp+=1
        self.blocked()
        self.job.ask.assert_not_called()

    def test_overlays_unknown_user_and_keyboard_do_not_leak(self):
        original=self.raw
        for value in [original.replace(b"u0 ",b"u10 "),original.replace(b"DIM_BEHIND",b"OTHER"),
                      original.replace(self.app.encode(),b"other"),original+original]:
            self.raw=value
            self.blocked()
        self.raw=original
        for change in [dict(ime_top=900),dict(system_handoff=True),dict(request_return=True),
                       dict(permission_window=True),dict(primary=False),dict(locked=True)]:
            with patch.dict(self.v,change):self.blocked()
        self.job.ask.assert_not_called()

    def test_changed_window_while_deciding_discards_rows(self):
        def switch(*a,**kw):
            self.raw=self.raw.replace(b"ab1",b"ac2")
            return ("review.read",{},[{}])
        self.job.ask.side_effect=switch
        self.blocked()

    def test_no_repeat_or_stealing_human_focus(self):
        self.p.owner_state.was_human.return_value=True
        self.blocked()
        self.p.owner_state.was_human.return_value=False
        self.s["sheet_attempt"]=self.s["panel_anchor"]
        self.blocked()
        self.s["flight"]="tap"
        self.assertFalse(sheet.recover(self.job))
        self.job.ask.assert_not_called()
