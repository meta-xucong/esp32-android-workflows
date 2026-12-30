"""Synthetic late native receipts. The return path never has a second dispatch."""
import json
from unittest.mock import Mock,patch
from types import SimpleNamespace as NS
from phoneflow import social_private_once as sp, social_media_reply as media
from phoneflow.publishing import TargetUnavailable
from test_m83_inbox_visual import Scenario
from test_m83_cast_composer import hint

go_inbox=sp.go_inbox


class Navigation(Scenario):
    def setUp(self):
        super().setUp()
        self.field.attrib.update({"class":"android.widget.EditText","resource-id":sp.native.SPECS["douyin"].package+":id/msg_et"})
        hint(self.field)
    def deliver(self,*,stale=False,foreign=False,changed=False):
        selected=NS(snapshot=tuple(self.rows[:2]))
        src=sp.pending_source(selected)
        rev=sp.source_request_id(self.item.scope,src)
        ev=dict(self.ev,request_id=rev if not changed else "another")
        media.mark(self.root,self.item.scope,"submitted",src,json.dumps(ev))
        proof=Mock()
        proof.resolver.return_value=("other","other") if foreign else self.item.scope[2:]
        if stale:
            self.field.set("text","old answer")
            self.field.set("showing-hint-text","false")
            self.p.renew_window.side_effect=lambda pkg:hint(self.field)
        self.sent=self.stack.enter_context(patch.object(media,"dispatch_reply",return_value="submitted"))
        self.stack.enter_context(patch.object(sp.ownership,"enroll",return_value="scope"))
        self.stack.enter_context(patch.object(sp,"go_inbox",go_inbox))
        self.stack.enter_context(patch.object(sp.native,"dismiss_private_notice",side_effect=lambda p,k,t:t))
        self.stack.enter_context(patch.object(sp,"inbox_rows",return_value=[]))
        self.back=self.stack.enter_context(patch.object(sp.native,"leave_chat"))
        return sp.submit_selected(self.root,self.item,self.p,{},proof,selected,"old answer",src,self.progress)


class Product(Navigation):
    def test_reuse_existing_view_and_return(self):
        self.visible.pop()
        self.assertEqual(self.deliver()["status"],"confirmed")
        self.assertEqual(media.get_pending(self.root,self.item.scope)["status"],"confirmed")
        self.back.assert_called_once()
        self.sent.assert_called_once()
        self.p.renew_window.assert_not_called()
    def test_already_open_recovery_only(self):
        self.visible.pop()
        self.assertIsNone(self.follow(opened=True))
        self.leave.assert_called_once()
        self.p.tap.assert_not_called()
        self.assertEqual(media.get_pending(self.root,self.item.scope)["status"],"confirmed")


class Compatibility(Navigation):
    def test_late_followup_not_lost_when_leaving(self):
        self.assertEqual(self.deliver(stale=True)["status"],"confirmed")
        self.sent.assert_called_once()
        self.p.renew_window.assert_called_once()
        self.back.assert_called_once()
        pending=media.get_pending(self.root,self.item.scope)
        self.assertEqual((pending["status"],pending["unread"]),("pending",1))
    def test_return_preserves_followup_without_typing(self):
        self.assertIsNone(self.follow(opened=True))
        self.leave.assert_called_once()
        self.p.tap.assert_not_called()
        self.assertEqual(media.get_pending(self.root,self.item.scope)["status"],"pending")


class Counterexamples(Navigation):
    def test_not_an_invitation_to_enter_a_focused_field(self):
        self.assertIsNone(sp.recent_proof(self.p,self.item,self.pending,None))
        self.field.set("showing-hint-text","false")
        with self.assertRaises(TargetUnavailable):self.follow(opened=True)
        self.leave.assert_not_called()
    def test_changed_sender(self):
        with self.assertRaises(TargetUnavailable):self.deliver(foreign=True)
        self.back.assert_not_called()
        self.sent.assert_called_once()
    def test_changed_revision(self):
        with self.assertRaises(TargetUnavailable):self.deliver(changed=True)
        self.back.assert_not_called()
        self.sent.assert_called_once()
    def test_human_input_stays_in_place(self):
        self.field.set("text","someone typing")
        with self.assertRaises(TargetUnavailable):self.deliver()
        self.back.assert_not_called()
        self.p.renew_window.assert_not_called()
        self.sent.assert_called_once()
