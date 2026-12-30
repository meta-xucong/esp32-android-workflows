"""Offline view/bitmap fixtures only. No handset, live registry or model."""
import json
import time
from contextlib import ExitStack, nullcontext
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from xml.etree.ElementTree import Element

from phoneflow import social_private_once as sp, social_media_reply as media
from phoneflow.adapters import social_inbox_visual as visual
from phoneflow.adapters.social_private_view import DOUYIN, XHS, inbox_rows
from phoneflow.assistant import scheduler
from phoneflow.device import hid_control
from phoneflow.device.android import LayoutUnavailable
from phoneflow.device.commands import PhoneOwnerActive, PhoneCallActive, StopRequested
from phoneflow.publishing import TargetUnavailable
from test_social_private_native import native_inbox, TARGET,n
from test_m83_douyin_receipt import Chat


def inbox(unread=False):
    tree,_,view,row=native_inbox(DOUYIN.package)
    if not unread:row.set("content-desc",TARGET+",old answer")
    return tree


def pixels(w=1216,h=2688,*,badge=True,mask=False,origin=(.93,.39),radius=.019):
    image=bytearray(b"\xff\xff\xff\xff"*(w*h))
    if badge:
        x,y=round(origin[0]*w),round(origin[1]*h)
        r=round(radius*w)
        for yy in range(y-r,y+r+1):
            for xx in range(x-r,x+r+1):
                j=4*(yy*w+xx)
                if mask and xx>=x-1:image[j:j+3]=b"\0\0\0"
                elif r*r>=(xx-x)**2+(yy-y)**2 and abs(xx-x)>2:
                    image[j:j+3]=b"\x55\x2c\xff"
                elif not mask and abs(xx-x)<=2 and abs(yy-y)>r*.54:
                    image[j:j+3]=b"\x55\x2c\xff"
    return w,h,image


def phone():
    p=Mock(cast_only=True,owner_stamp=2)
    p.state.return_value=dict(package=DOUYIN.package,activity="main",primary=True,rotation=0,width=1216,
                              height=2688,touch=0,awake=True,locked=False,ime_top=0)
    p.capture.return_value=b"test"
    p.keyboard_visible.return_value=False
    return p


class Scenario(Chat):
    def setUp(self):
        super().setUp()
        self.item=replace(self.item,epoch="old-consent",name=TARGET)
        self.auth=self.policy["auto"]
        self.pending=dict(self.pending,status="submitted",evidence=json.dumps(self.ev))
        media.remember_unread(self.root,self.item.scope,1,identity_verified=True)
        media.mark(self.root,self.item.scope,"submitted",self.pending["source"],self.pending["evidence"])
        self.pending=media.get_pending(self.root,self.item.scope)
        self.p=phone()
        self.p.layout.return_value=inbox()
        self.lines=[(TARGET,(408,965)),("different",(441,1056))]
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        self.guard=Mock()
        self.progress=Mock()
        self.frame=self.stack.enter_context(patch.object(visual.windows_ocr,"pixels",return_value=pixels(mask=True)))
        self.ocr=self.stack.enter_context(patch.object(visual.windows_ocr,"locations",return_value=self.lines))
        self.stack.enter_context(patch.object(sp,"still_allowed",return_value=True))
        self.stack.enter_context(patch.object(sp.native,"require_ready"))
        self.stack.enter_context(patch.object(sp.native.ContactProof,"resolver",return_value=self.item.scope[2:]))
        self.visible=[dict(actor=r[0],kind=r[1],text=r[2],truncated=False) for r in self.rows]
        self.field=Element("node",dict(text="",focused="false"))
        self.stack.enter_context(patch.object(sp,"observed_rows",return_value=(self.visible,self.field)))
        self.leave=self.stack.enter_context(patch.object(sp,"go_inbox"))
    def scan(self,source=None):
        return visual.refresh_idle(self.p,source if source is not None else inbox(),DOUYIN,
                                   {TARGET:"old answer"},self.guard,self.progress)
    def follow(self,*,opened=False):
        return sp._cast_followup(self.root,self.p,self.item,self.pending,self.auth,inbox(),
                                 self.guard,self.progress,already_open=opened)
    def run_cycle(self,refresh):
        first=inbox()
        fresh=inbox(unread=refresh)
        chat=Element("hierarchy")
        self.p.layout.side_effect=[first,fresh,chat]
        binding=dict(device_id="one",revision="new",stable=True)
        target=self.auth["target"]
        run=dict(plan="old",epoch=5,spec=dict(kind="mobile_agent",device="one",platforms=["douyin"],
                 bound={"binding":binding},auto=dict(mode="social_dynamic",targets=[target],
                 media_targets=[target],policy="local",decider="codex_session")))
        occ=NS(run=run,remaining_items=1,check=Mock(),platforms={"douyin"},deadline=time.monotonic()+30,
               active=lambda:True,for_scan=Mock(return_value=Mock()))
        app=NS(work=self.root,access=Mock())
        app.access.binding.return_value=dict(config={})
        with ExitStack() as stack:
            def fake(obj,key,value):
                return stack.enter_context(patch.object(obj,key,return_value=value))
            fake(sp,"session",nullcontext((self.p,binding,None)))
            fake(sp,"contacts",[self.item]);fake(sp,"mark_attempt",True)
            fake(sp,"YieldingProvider",Mock());fake(sp,"asdict",{})
            fake(sp.model,"load_settings",{});fake(sp.model,"require_social_private",None)
            fake(sp.live,"binding",({"_binding":binding},None,None))
            fake(sp.reply_context,"resolve",{"profile":{}});fake(sp.reply_context,"matches",True)
            fake(sp.native,"open_app",None);fake(sp.native,"recover_pending_profile",first)
            fake(hid_control,"controller",self.p.hid)
            from phoneflow.assistant import private_media
            fake(private_media,"resume_sheet",first)
            normal=fake(sp,"one",dict(status="submitted"))
            generic=fake(sp.native,"own_inbox",None)
            result=sp.run(app,"douyin","one",send=False,agent_draft=True,occurrence=occ,
                          scope_guard=self.guard,expected_binding=binding,progress=self.progress)
            generic.assert_not_called()
            normal.assert_called_once()
            self.assertIs(normal.call_args.kwargs["open_view"],chat)
            self.assertIs(normal.call_args.kwargs["agent_occurrence"],occ)
            self.assertEqual(result["status"],"completed")
            self.p.tap.assert_called_once_with(*inbox_rows(fresh,[TARGET],DOUYIN)[0].point)
            self.assertEqual(media.get_pending(self.root,self.item.scope)["status"],"pending")
            with scheduler.database(self.root) as db:
                self.assertEqual([r[0] for r in db.execute("SELECT status FROM send_grants")],["submitted"])


class Product(Scenario):
    def test_fresh_native_badge_resumes_same_event(self):
        self.run_cycle(True)
    def test_unchanged_tree_needs_visual_and_real_new_turn(self):
        self.run_cycle(False)
    def test_masked_badge_with_changed_preview(self):
        hit=self.scan()
        self.assertEqual((hit.reason,hit.candidate),("badge",TARGET))
        self.p.renew_window.assert_called_once_with(DOUYIN.package)
        self.p.tap.assert_not_called()
    def test_quiet_does_not_refresh_or_move(self):
        self.frame.return_value=pixels(badge=False)
        self.ocr.return_value=[self.lines[0],("old answer",(400,1055))]
        self.assertFalse(self.scan().reason)
        self.p.capture.assert_called_once()
        self.p.renew_window.assert_not_called()
        self.p.tap.assert_not_called()
    def test_no_badge_preview_disagreement_refreshes_only(self):
        self.frame.return_value=pixels(badge=False)
        result=self.scan()
        self.assertEqual((result.reason,result.candidate),("preview",""))
        self.p.tap.assert_not_called()
    def test_cleared_badge_visual_native_preview_and_history(self):
        tree,_,_,row=native_inbox(DOUYIN.package)
        row.set("content-desc",TARGET+",different")
        n(row,DOUYIN.package,"android.widget.TextView","[258,1010][520,1090]",text="different")
        self.frame.return_value=pixels(badge=False)
        self.p.layout.return_value=tree
        self.assertEqual(self.scan(tree).candidate,TARGET)
        self.p.layout.return_value=inbox()
        self.assertEqual(self.scan(tree).candidate,"")
    def test_already_in_chat_does_not_reopen(self):
        self.assertIsNotNone(self.follow(opened=True))
        self.p.tap.assert_not_called()
        self.assertEqual(media.get_pending(self.root,self.item.scope)["unread"],1)
    def test_followup_with_existing_receipt(self):
        media.mark(self.root,self.item.scope,"confirmed",self.pending["source"],self.pending["evidence"])
        self.pending=media.get_pending(self.root,self.item.scope)
        self.assertIsNotNone(self.follow())
        self.assertEqual(media.get_pending(self.root,self.item.scope)["status"],"pending")


class Compatibility(Scenario):
    def test_different_screen_sizes_and_mask(self):
        for w,h in ((720,1600),(1080,2400),(1216,2688),(1440,3040)):
            for hidden in (False,True):
                _,_,image=pixels(w,h,mask=hidden)
                self.assertTrue(visual._badge(image,w,h,(0,round(.33*h),w,round(.425*h))))
    def test_missing_ocr_only_renews_without_targeting(self):
        self.ocr.side_effect=OSError()
        self.assertEqual(self.scan().candidate,"")
        self.p.renew_window.assert_called_once()
    def test_empty_frame_and_resolution_change(self):
        self.p.capture.side_effect=LayoutUnavailable()
        self.assertEqual(self.scan().reason,"unavailable")
        self.p.capture.side_effect=None
        self.frame.return_value=pixels(720,1600)
        self.assertEqual(self.scan().reason,"unavailable")
        self.p.tap.assert_not_called()
    def test_legacy_device_unaffected(self):
        self.p.cast_only=False
        self.assertFalse(self.scan().reason)
        self.p.capture.assert_not_called()
    def test_handoff_recovers_from_saved_actual_incoming(self):
        self.visible.append(dict(actor="customer",kind="image",text="test"))
        self.follow()
        updated=media.get_pending(self.root,self.item.scope)
        self.assertEqual((updated["unread"],updated["status"]),(2,"pending"))
        self.assertEqual(updated["source"],self.pending["source"])
        with self.assertRaises(TargetUnavailable):self.follow()
        self.p.tap.assert_called_once()
    def test_call_touch_cancel_and_app_switch(self):
        for fault in (PhoneOwnerActive(),PhoneCallActive(),StopRequested()):
            self.p.guard_call.side_effect=fault
            with self.assertRaises(type(fault)):self.scan()
        self.p.guard_call.side_effect=None
        s=self.p.state.return_value
        self.p.state.side_effect=[s,dict(s,activity="another")]
        with self.assertRaises(LayoutUnavailable):self.scan()
        self.p.renew_window.assert_not_called()
        self.p.tap.assert_not_called()


class Counterexamples(Scenario):
    def test_no_transfer_unknown_reserved_spent_or_other_plan(self):
        for status in ("unknown","reserved","not_submitted"):
            with scheduler.database(self.root,True) as db:
                db.execute("UPDATE send_grants SET status=?",(status,))
            with self.assertRaises(TargetUnavailable):self.follow()
        with scheduler.database(self.root,True) as db:db.execute("UPDATE send_grants SET status='submitted'")
        self.auth=dict(self.auth,plan="another")
        with self.assertRaises(TargetUnavailable):self.follow()
        self.p.tap.assert_not_called()
    def test_no_followup_does_not_manufacture_unread(self):
        self.visible.pop()
        self.assertIsNone(self.follow())
        self.leave.assert_called_once()
        self.assertEqual(media.get_pending(self.root,self.item.scope)["status"],"confirmed")
    def test_time_and_presence_never_substitute_for_preview(self):
        tree,_,_,row=native_inbox(DOUYIN.package)
        row.set("content-desc",TARGET+",different")
        n(row,DOUYIN.package,"android.widget.TextView","[1000,917][1155,975]",text="different")
        self.frame.return_value=pixels(badge=False)
        self.p.layout.return_value=tree
        self.assertFalse(self.scan(tree).candidate)
    def test_wrong_sender_or_human_edit_or_truncation(self):
        self.field.set("text","manual")
        with self.assertRaises(TargetUnavailable):self.follow(opened=True)
        self.field.set("text","")
        self.visible[-1]["truncated"]=True
        with self.assertRaises(TargetUnavailable):self.follow(opened=True)
        self.visible[-1]["truncated"]=False
        self.visible[-2]["text"]="not the original"
        with self.assertRaises(TargetUnavailable):self.follow(opened=True)
        self.assertEqual(media.get_pending(self.root,self.item.scope),self.pending)
        self.p.tap.assert_not_called()
    def test_red_dot_or_changed_name_alone_insufficient(self):
        self.ocr.return_value=[("other",(408,965)),self.lines[1]]
        self.assertFalse(self.scan().candidate)
        self.ocr.return_value=[self.lines[0],("old answer",(415,1052))]
        self.assertFalse(self.scan().candidate)
        self.p.tap.assert_not_called()
    def test_duplicate_name_and_hidden_inbox_rejected(self):
        tree,_,view,row=native_inbox(DOUYIN.package)
        view.append(deepcopy(row))
        self.p.layout.return_value=tree
        self.assertFalse(self.scan().candidate)
        n(view,DOUYIN.package,"android.widget.EditText","[111,2200][511,2350]","msg_et")
        self.assertFalse(self.scan(tree).candidate)
        self.p.tap.assert_not_called()
    def test_red_avatar_and_top_notice_are_not_right_edge_badges(self):
        self.ocr.return_value=[]
        for origin in ((.08,.39),(.92,.05)):
            self.frame.return_value=pixels(origin=origin)
            self.assertFalse(self.scan().reason)
