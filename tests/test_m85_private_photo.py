"""Native calibration-card routes. Anonymized shapes, no hardware or galleries."""
from types import SimpleNamespace
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET
import unittest

from phoneflow.adapters import private_photo as photo, social_identity as native
from phoneflow.assistant import private_card as job
from phoneflow.publishing import TargetUnavailable
from test_social_private_native import n
from test_m84_test_card import thumbnail


def fixture(platform, dim=False, unit=12):
    k, _, raw = thumbnail(unit)
    w, h = k*3, k*6
    package = native.SPECS[platform].package
    def page():
        tree = ET.Element("hierarchy")
        root = n(tree, package, "android.widget.FrameLayout", f"[0,0][{w},{h}]")
        return tree, root
    def node(parent, cls, rect, text="", click=False):
        a,b,c,d = [round(v*k) for v in rect]
        return n(parent, package, "android.widget."+cls, f"[{a},{b}][{c},{d}]", text=text, click=click)
    def toolbar(top):
        tree, root = page()
        field = node(root, "EditText", (.3,top,1.8,top+.3))
        for x, title in [(2.05,"表情"), (2.6,"更多面板")]:
            node(root, "ImageView", (x,top,x+.25,top+.25), title if platform=="douyin" else "", True)
        return tree, root, field
    def display(dark=False):
        g = bytearray(w*h*4)
        tile = bytes(round(v*.66) for v in raw) if dark else raw
        for y in range(k):
            i = 4*(w*(k+y)+k)
            g[i:i+4*k] = tile[4*k*y:4*k*(y+1)]
        return w, h, bytes(g)
    panel, _, ed = toolbar(5.6)
    menu, controls, opened = toolbar(3.7)
    action = node(controls,"LinearLayout",(.2,4.4,.8,5.1),click=platform=="douyin")
    node(action,"TextView",(.3,4.9,.7,5.05),"相册")
    gallery, root = page()
    node(root,"ImageView",(.1,.1,.3,.35),"关闭" if platform=="xhs" else "取消",True)
    node(root,"ImageView",(1,1,2,2),click=True)
    if platform == "douyin":
        node(root,"TextView",(1.7,1,2,1.3),"未选中/复选框",True)
        final = ET.fromstring(ET.tostring(gallery))
        root = final[0]
        root[-1].set("text","已选中/复选框")
        node(root,"Button",(2.1,5.55,2.95,5.95),"发送(1)",True)
        original = display(dim)
    else:
        final, root = page()
        node(root,"ImageView",(.1,.1,.3,.35),"返回",True)
        node(root,"ImageView",(0,0,3,6))
        node(root,"TextView",(2.3,5.53,2.9,5.95),"发送",True)
        large = thumbnail(3*unit)[2]
        pad = bytes(w*w*2)
        original = w,h,pad+large+pad
    return SimpleNamespace(**locals())


def route(f):
    p = Mock()
    p.layout.side_effect = [f.panel, f.menu, f.gallery, f.final]
    p.capture.side_effect = [f.display(), f.original]
    p.control.remaining.return_value = 60
    p.state.return_value = dict(activity=photo.DY_PICK if f.platform=="douyin" else photo.XHS_PICK,
                               touch=5, width=f.w, height=f.h, primary=True, rotation=0, locked=False,
                               package=f.package, public_window=7)
    return p


def prepare(f, p):
    with patch.object(photo,"pixels",side_effect=lambda img,remaining:img):
        ready = photo.select(p,f.platform,Mock(side_effect=[f.ed, f.opened]),lambda:None)
        if f.platform=="xhs":
            p.state.return_value.update(activity=photo.XHS_VIEW)
        return ready.prepare()


class Product(unittest.TestCase):
    def test_choose_and_submit_at_different_actions(self):
        for app in ("xhs","douyin"):
            f = fixture(app, True)
            p = route(f)
            submit = prepare(f,p)
            self.assertEqual(p.tap.call_count,3)
            submit(Mock())
            self.assertEqual(p.tap.call_args.args,photo.centre(f.final[0][-1]))
            self.assertEqual(p.capture.call_count,2)

    def test_both_platforms_and_sizes(self):
        for app in ("xhs","douyin"):
            for unit in (8,17,36):
                f = fixture(app, unit=unit)
                self.assertEqual(photo.tile(f.gallery,app,f.display()),
                                 photo.centre(f.gallery[0][-1]))
                self.assertEqual(photo.submission(f.final,app,f.original),photo.centre(f.root[-1]))


class Compatibility(unittest.TestCase):
    def test_delayed_window_only_repeats_read(self):
        p=Mock()
        p.layout.side_effect=[photo.LayoutUnavailable(), "ok"]
        self.assertEqual(photo.observe(p,"app",lambda t:t),"ok")
        p.renew_window.assert_called_once_with("app")
        p.tap.assert_not_called()
        p.layout.side_effect = TargetUnavailable()
        with self.assertRaises(TargetUnavailable):
            photo.observe(p,"app",lambda t:t)
        self.assertEqual(p.layout.call_count,4)

    def test_empty_notification_and_tail(self):
        with patch.object(job,"inbox_rows",return_value=[SimpleNamespace(name="test",unread=0)]):
            self.assertEqual(job.recipient(None,"douyin","a","c",[["a","c","test",3,True]]),"test")
        p=Mock()
        p.keyboard_visible.return_value=False
        proof=Mock(platform="douyin",account="a",contact="c")
        proof.resolver.return_value=("a","c")
        msgs = [dict(actor="operator",kind="text",text=str(i)+job.social.TEST_MARKER) for i in range(3)]
        tail = [job.digest(v) for v in job.media.signature(msgs)[-2:]]
        with patch.object(job.social,"observed_rows",return_value=(msgs,"field")), patch.object(job.view,"editor_busy",return_value=False):
            self.assertEqual(job.editor(p,proof,None,tail),"field")
            msgs.append(dict(actor="customer",kind="text",text="新消息"))
            with self.assertRaises(TargetUnavailable):job.editor(p,proof,None,tail)


class Counterexamples(unittest.TestCase):
    def test_no_arbitrary_photo_or_mismatched_picker(self):
        for app in ("xhs","douyin"):
            f=fixture(app)
            blank=f.w, f.h, bytes(f.w*f.h*4)
            with self.assertRaises(TargetUnavailable):photo.tile(f.gallery,app,blank)
            with self.assertRaises(TargetUnavailable):photo.submission(f.final,app,blank)
            f.gallery[0].append(f.gallery[0][1])
            with self.assertRaises(TargetUnavailable):photo.tile(f.gallery,app,f.display())
            f.root[-1].set("text","发送(2)")
            with self.assertRaises(TargetUnavailable):photo.submission(f.final,app,f.original)

    def test_selected_elsewhere_or_extra_selection(self):
        for duplicate in (True,False):
            f=fixture("douyin",True)
            if duplicate:f.root.append(f.root[-2])
            else:f.root[-2].set("bounds","[60,120][98,157]")
            with self.assertRaises(TargetUnavailable):photo.submission(f.final,f.platform,f.original)

    def test_lost_window_human_and_rotation_do_not_send(self):
        for field in (dict(primary=False),dict(touch=6),dict(public_window=8),dict(rotation=1),
                      dict(package="other"),dict(activity="other"),dict(locked=True)):
            f=fixture("douyin")
            p=route(f)
            send=prepare(f,p)
            p.state.return_value.update(field)
            with self.assertRaises(TargetUnavailable):send(Mock())
            self.assertEqual(p.tap.call_count,3)

    def test_body_change_and_horizontal_strip_rejected(self):
        f=fixture("xhs")
        w,h,frame=f.original
        for l,t,r,b in ((120,340,200,430),(0,354,w,366)):
            changed=bytearray(frame)
            for y in range(t,b):
                changed[4*(y*w+l):4*(y*w+r)]=bytes((r-l)*4)
            with self.assertRaises(TargetUnavailable):
                photo.submission(f.final,"xhs",(w,h,bytes(changed)))

    def test_same_generic_media_not_a_test_thread(self):
        p=Mock()
        p.keyboard_visible.return_value=False
        proof=Mock(platform="douyin",account="a",contact="c")
        proof.resolver.return_value=("a","c")
        msgs=[dict(actor="operator",kind="image",text="[表情]")]*2
        tail=[job.digest(v) for v in job.media.signature(msgs)]
        with patch.object(job.social,"observed_rows",return_value=(msgs,"field")), patch.object(job.view,"editor_busy",return_value=False):
            with self.assertRaises(TargetUnavailable):job.editor(p,proof,None,tail)

    def test_group_label_rejected(self):
        f=fixture("xhs")
        f.node(f.panel[0],"TextView",(.7,.2,1.5,.4),"群成员")
        proof=Mock(platform="xhs",account="a",contact="c")
        proof.resolver.return_value=("a","c")
        with patch.object(job.social,"observed_rows") as read:
            with self.assertRaises(TargetUnavailable):job.editor(Mock(),proof,f.panel,[])
            read.assert_not_called()


class Recovery(unittest.TestCase):
    def test_recognized_preview_only_exits_to_chat(self):
        f=fixture("xhs")
        p=route(f)
        p.layout.side_effect=[f.final,f.gallery]
        p.capture.side_effect=[f.original,f.display()]
        status=p.state.return_value
        status.update(activity=photo.XHS_VIEW)
        def tap(*args):
            status.update(activity=photo.XHS_PICK if status["activity"]==photo.XHS_VIEW else "ChatActivity")
        p.tap.side_effect=tap
        with patch.object(photo,"pixels",side_effect=lambda img,remaining:img):
            photo.recover_picker(p,"xhs",lambda:None)
        self.assertEqual([call.args for call in p.tap.call_args_list],
                         [photo.centre(f.root[0]),photo.centre(f.gallery[0][0])])

    def test_pure_cast_never_uses_usb(self):
        with patch.dict("os.environ",PHONEFLOW_CAST_ONLY="1",PHONEFLOW_USB_REQUEST_VIEW="1"), \
                patch("phoneflow.device.usb_return.bind") as bind:
            with self.assertRaises(TargetUnavailable):job.exit_lost_gallery(Mock(),lambda:True)
            bind.assert_not_called()

    def test_loss_then_window_replacement_cannot_reuse_close_target(self):
        from phoneflow.device import usb_return as usb
        from contextlib import ExitStack
        p,port=Mock(),Mock()
        pkg=native.SPECS["xhs"].package
        p.state.return_value=dict(awake=True,locked=False,ime_top=0,package="",activity="",primary=True,
                                  width=540,height=1200,focus_gap="missing_source",rotation=0,touch=1)
        p.owner_package=pkg
        p.owner_state.was_human.return_value=False
        p.control.remaining.return_value=5
        focus=(pkg,photo.XHS_PICK)
        with ExitStack() as st:
            def mock(obj,k,**kw):
                return st.enter_context(patch.object(obj,k,**kw))
            mock(usb,"bind",return_value=port)
            mock(usb,"enabled",return_value=True)
            mock(usb.obs,"main_focus",return_value=focus)
            mock(usb.obs,"modal_hint",return_value=False)
            mock(usb.obs,"primary_window",side_effect=[b"mCurrentFocus=Window{aaa u0 ",b"mCurrentFocus=Window{bbb u0 "])
            st.enter_context(patch("phoneflow.device.windows_ocr.pixels",return_value=(540,1200,b"")))
            st.enter_context(patch("phoneflow.device.windows_ocr.locations",return_value=[("照片",0),("视频",1)]))
            st.enter_context(patch("phoneflow.assistant.visual_interruptions.close_marks",return_value=[(50,80)]))
            ctrl=mock(job.hid_control,"controller")
            with self.assertRaises(TargetUnavailable):job.exit_lost_gallery(p,lambda:True)
            ctrl.assert_not_called()

    def test_arrow_hides_the_tile_move_without_press_then_match(self):
        f=fixture("douyin",True)
        p=route(f)
        p.layout.side_effect=[f.panel,f.menu,f.gallery,f.final,f.final]
        p.capture.side_effect=[f.display(),(f.w,f.h,bytes(f.w*f.h*4)),f.original]
        send=prepare(f,p)
        p.hid.pointer.assert_called_once_with("point",f.w//3,f.h//16)
        self.assertEqual(p.tap.call_count,3)
        reserve=Mock()
        send(reserve)
        reserve.assert_called_once()
        self.assertEqual(p.tap.call_count,4)

    def test_no_pointer_for_invalid_count_or_missing_window(self):
        for missing in (True,False):
            f=fixture("douyin",True)
            p=route(f)
            p.layout.side_effect=[f.panel,f.menu,f.gallery,
                                  photo.LayoutUnavailable() if missing else f.final,f.final]
            p.capture.side_effect=[f.display(),f.original,f.original]
            if missing:prepare(f,p)
            else:
                f.root[-1].set("text","发送(2)")
                with self.assertRaises(TargetUnavailable):prepare(f,p)
            p.hid.pointer.assert_not_called()
            self.assertEqual(p.tap.call_count,3)

    def test_recovery_moves_only_to_reveal_then_cancels(self):
        f=fixture("douyin",True)
        p=route(f)
        p.layout.side_effect=[f.final,f.final]
        p.capture.side_effect=[(f.w,f.h,bytes(f.w*f.h*4)),f.original]
        p.tap.side_effect=lambda *a:p.state.return_value.update(activity="ChatActivity")
        with patch.object(photo,"pixels",side_effect=lambda img,remaining:img):
            photo.recover_picker(p,"douyin",lambda:None)
        p.hid.pointer.assert_called_once()
        p.tap.assert_called_once_with(*photo.centre(f.root[0]))
